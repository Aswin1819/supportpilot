"""Data access helpers. Every function takes a connection opened by `db.tenant_tx`, so RLS
already restricts it to one tenant; the explicit tenant_id arguments are for INSERTs (the
policy's WITH CHECK verifies them)."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

import psycopg
from cryptography.fernet import Fernet
from psycopg.types.json import Jsonb

from .config import get_settings
from .redaction import PiiVault, redact_text


def _fernet() -> Fernet:
    """Fernet for the PII vault. Locally any non-empty passphrase is accepted (a key is
    derived from it); deployed environments must supply a real Fernet key."""
    s = get_settings()
    raw = s.pii_vault_key.encode()
    try:
        return Fernet(raw)
    except ValueError:
        if not s.is_local or not raw:
            raise RuntimeError("PII_VAULT_KEY must be a Fernet key (Fernet.generate_key())") from None
        return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))


# ------------------------------------------------------------------ conversations
def create_conversation(conn: psycopg.Connection, tenant_id, channel: str = "web") -> str:
    row = conn.execute(
        "INSERT INTO conversations (tenant_id, channel) VALUES (%s, %s) RETURNING id",
        (str(tenant_id), channel),
    ).fetchone()
    return str(row["id"])


def lock_conversation(conn: psycopg.Connection, conversation_id: str) -> dict | None:
    # FOR UPDATE serializes concurrent turns in the same conversation (double-click on "send").
    return conn.execute("SELECT * FROM conversations WHERE id = %s FOR UPDATE", (conversation_id,)).fetchone()


def save_conversation(conn: psycopg.Connection, conversation_id: str, state: dict, status: str) -> None:
    conn.execute(
        "UPDATE conversations SET state = %s, status = %s, updated_at = now() WHERE id = %s",
        (Jsonb(state), status, conversation_id),
    )


def load_messages(conn: psycopg.Connection, conversation_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT role, content FROM messages WHERE conversation_id = %s ORDER BY id", (conversation_id,)
    ).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in rows]


def append_message(
    conn: psycopg.Connection, tenant_id, conversation_id: str, role: str, content: Any
) -> None:
    conn.execute(
        "INSERT INTO messages (tenant_id, conversation_id, role, content) VALUES (%s, %s, %s, %s)",
        (str(tenant_id), conversation_id, role, Jsonb(content)),
    )


# ------------------------------------------------------------------ PII vault
def load_vault(conn: psycopg.Connection, conversation_id: str) -> PiiVault:
    f = _fernet()
    rows = conn.execute(
        "SELECT token, ciphertext FROM pii_vault WHERE conversation_id = %s", (conversation_id,)
    ).fetchall()
    return PiiVault(entries={r["token"]: f.decrypt(r["ciphertext"].encode()).decode() for r in rows})


def save_vault(conn: psycopg.Connection, tenant_id, conversation_id: str, vault: PiiVault) -> None:
    f = _fernet()
    for token, raw in vault.new_entries.items():
        conn.execute(
            "INSERT INTO pii_vault (tenant_id, conversation_id, token, ciphertext) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (str(tenant_id), conversation_id, token, f.encrypt(raw.encode()).decode()),
        )
    vault.new_entries.clear()


# ------------------------------------------------------------------ audit
def _redact_detail(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        return {k: _redact_detail(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_detail(v) for v in obj]
    return obj


def audit(
    conn: psycopg.Connection,
    tenant_id,
    actor_type: str,
    actor_id: str | None,
    action: str,
    conversation_id: str | None = None,
    detail: dict | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_events (tenant_id, actor_type, actor_id, action, conversation_id, detail) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (
            str(tenant_id),
            actor_type,
            actor_id,
            action,
            conversation_id,
            Jsonb(_redact_detail(json.loads(json.dumps(detail or {}, default=str)))),
        ),
    )


# ------------------------------------------------------------------ refunds
def refunded_or_reserved_cents(conn: psycopg.Connection, order_id: str) -> int:
    """Money already refunded or waiting for approval on this order (prevents double refunds
    across conversations, processes and channels — the DB is the source of truth)."""
    row = conn.execute(
        "SELECT coalesce(sum(amount_cents), 0) AS s FROM refunds WHERE order_id = %s "
        "AND status IN ('pending', 'approved', 'executed')",
        (order_id,),
    ).fetchone()
    return int(row["s"])


def refunds_for_order(conn: psycopg.Connection, order_id: str) -> list[dict]:
    return conn.execute(
        "SELECT amount_cents, currency, status, requested_at FROM refunds WHERE order_id = %s "
        "ORDER BY requested_at",
        (order_id,),
    ).fetchall()


def auto_refunded_cents(conn: psycopg.Connection, order_id: str) -> int:
    """Money on this order refunded (or being refunded) without a human approval. The automatic
    limit applies to this running total, so splitting a large refund into small ones (across
    conversations or MCP calls) still goes to the approval queue."""
    row = conn.execute(
        "SELECT coalesce(sum(amount_cents), 0) AS s FROM refunds WHERE order_id = %s "
        "AND NOT requires_approval AND status IN ('pending', 'executed')",
        (order_id,),
    ).fetchone()
    return int(row["s"])


def lock_order(conn: psycopg.Connection, tenant_id: str, order_id: str) -> None:
    """Serialize refund decisions per order until the transaction ends, so two conversations
    can't both pass the balance and limit checks before either inserts its refund."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"refund:{tenant_id}:{order_id}",))


def insert_refund(conn: psycopg.Connection, **f) -> dict:
    return conn.execute(
        """INSERT INTO refunds (tenant_id, conversation_id, order_id, order_name, payment_ref, amount_cents,
                                currency, reason, requires_approval, status, idempotency_key)
           VALUES (%(tenant_id)s, %(conversation_id)s, %(order_id)s, %(order_name)s, %(payment_ref)s,
                   %(amount_cents)s, %(currency)s, %(reason)s, %(requires_approval)s, %(status)s, %(idempotency_key)s)
           ON CONFLICT (idempotency_key) DO UPDATE SET idempotency_key = EXCLUDED.idempotency_key
           RETURNING *""",
        {**f, "tenant_id": str(f["tenant_id"])},
    ).fetchone()


def update_refund(conn: psycopg.Connection, refund_id: str, **fields) -> dict:
    sets = ", ".join(f"{k} = %({k})s" for k in fields)
    return conn.execute(
        f"UPDATE refunds SET {sets} WHERE id = %(id)s RETURNING *", {**fields, "id": refund_id}
    ).fetchone()


def get_refund(conn: psycopg.Connection, refund_id: str, for_update: bool = False) -> dict | None:
    q = "SELECT * FROM refunds WHERE id = %s" + (" FOR UPDATE" if for_update else "")
    try:
        return conn.execute(q, (refund_id,)).fetchone()
    except psycopg.errors.InvalidTextRepresentation:
        return None


def list_refunds(
    conn: psycopg.Connection, status: str = "pending", approvals_only: bool = True
) -> list[dict]:
    q = "SELECT * FROM refunds WHERE true"
    params: list = []
    if approvals_only:
        q += " AND requires_approval"
    if status != "all":
        q += " AND status = %s"
        params.append(status)
    return conn.execute(q + " ORDER BY requested_at DESC LIMIT 200", params).fetchall()


# ------------------------------------------------------------------ handoffs
def open_handoff(conn: psycopg.Connection, conversation_id: str) -> dict | None:
    return conn.execute(
        "SELECT * FROM handoffs WHERE conversation_id = %s AND status = 'open' ORDER BY created_at LIMIT 1",
        (conversation_id,),
    ).fetchone()


def create_handoff(conn: psycopg.Connection, tenant_id, conversation_id: str | None, reason: str) -> dict:
    return conn.execute(
        "INSERT INTO handoffs (tenant_id, conversation_id, reason) VALUES (%s, %s, %s) RETURNING *",
        (str(tenant_id), conversation_id, redact_text(reason)),
    ).fetchone()
