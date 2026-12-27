"""HTTP API (port 8104).

Public (customer widget):   /v1/tenants/{slug}/...
Staff (OIDC bearer token):  /v1/me, /v1/approvals, /v1/conversations, /v1/handoffs, /v1/audit, /v1/settings
Ops:                        /healthz, /readyz, /metrics
"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import UTC, datetime

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from . import db, notify, observability, repo, sla
from .agent.loop import handle_customer_message
from .agent.tools import execute_refund
from .auth import Principal, current_principal, require
from .config import get_settings
from .integrations.adapters import get_integrations
from .llm.base import LLMClient, LLMUnavailable, get_llm_client
from .observability import get_logger, tracer

log = get_logger("supportpilot.api")

_llm: dict[str, LLMClient] = {}


def llm_client() -> LLMClient:
    if "c" not in _llm:
        _llm["c"] = get_llm_client()
    return _llm["c"]


def set_llm_client(c: LLMClient) -> None:
    _llm["c"] = c


# Request bodies live at module level so FastAPI can resolve the annotations.
class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class Decision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class SettingsIn(BaseModel):
    auto_refund_limit_cents: int = Field(ge=0, le=1_000_000)
    max_refunds_per_conversation: int = Field(ge=0, le=10)
    currency: str | None = None  # read-only; ignored


def create_app() -> FastAPI:
    observability.configure("supportpilot-api")
    s = get_settings()
    s.check_production_safety()
    app = FastAPI(title="SupportPilot API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(s.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def trace_and_log(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
        start = time.perf_counter()
        with tracer.start_as_current_span(f"{request.method} {request.url.path}") as span:
            span.set_attribute("http.request_id", rid)
            try:
                response = await call_next(request)
            except Exception:
                log.exception("unhandled_error", path=request.url.path, request_id=rid)
                response = JSONResponse({"detail": "internal error", "request_id": rid}, status_code=500)
            span.set_attribute("http.status_code", response.status_code)
        response.headers["X-Request-ID"] = rid
        if request.url.path not in ("/healthz", "/metrics"):
            log.info(
                "http_request",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                duration_ms=round((time.perf_counter() - start) * 1000, 1),
                request_id=rid,
            )
        return response

    # ------------------------------------------------------------------ ops
    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/readyz")
    def readyz():
        with db.unscoped_tx() as conn:
            conn.execute("SELECT 1")
        return {"ok": True, "llm": llm_client().name}

    @app.get("/metrics")
    def metrics():
        return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # ------------------------------------------------------------------ public widget
    def tenant_by_slug(slug: str) -> dict:
        tid = db.resolve_tenant(slug)
        if not tid:
            raise HTTPException(404, "unknown store")
        return db.get_tenant(tid)

    @app.get("/v1/tenants/{slug}/public-config")
    def public_config(slug: str):
        t = tenant_by_slug(slug)
        return {
            "slug": t["slug"],
            "name": t["name"],
            "auto_refund_limit_cents": t["auto_refund_limit_cents"],
            "currency": t["currency"],
            "integrations_mode": get_integrations(t["store_fixture"]).mode,
            "llm": llm_client().name,
        }

    @app.post("/v1/tenants/{slug}/conversations")
    def new_conversation(slug: str):
        t = tenant_by_slug(slug)
        with db.tenant_tx(t["id"]) as conn:
            cid = repo.create_conversation(conn, t["id"], "web")
            repo.audit(conn, t["id"], "customer", None, "conversation.started", cid, {})
        return {"conversation_id": cid}

    @app.post("/v1/tenants/{slug}/conversations/{cid}/messages")
    def post_message(slug: str, cid: uuid.UUID, body: MessageIn):
        t = tenant_by_slug(slug)
        try:
            r = handle_customer_message(t, str(cid), body.text, llm_client())
        except KeyError:
            raise HTTPException(404, "conversation not found") from None
        except LLMUnavailable as e:
            # The model backend failed before any tool ran, so the turn rolled back. (If tools had
            # already run, the loop commits them and returns a fallback reply instead.)
            log.error("llm_unavailable", tenant=slug, error=str(e))
            raise HTTPException(
                503, "The assistant is unavailable right now. Please try again shortly."
            ) from None
        events = r.events if s.expose_agent_trace else []
        return {
            "reply": r.reply,
            "status": r.status,
            "pending_confirmation": r.pending_confirmation,
            "events": events,
        }

    # ------------------------------------------------------------------ staff
    @app.get("/v1/me")
    def me(p: Principal = Depends(current_principal)):
        t = db.get_tenant(p.tenant_id)
        return {**p.__dict__, "tenant_name": t["name"] if t else p.tenant_slug}

    def _approval_out(r: dict, sla_hours: int | None = None) -> dict:
        out = {
            k: (str(v) if k in {"id", "conversation_id"} and v else v)
            for k, v in r.items()
            if k not in {"tenant_id", "payment_ref", "idempotency_key", "requires_approval"}
        }
        return {**out, **sla.sla_fields(r, sla_hours)}

    @app.get("/v1/approvals")
    def approvals(status: str = "pending", p: Principal = Depends(require("agent"))):
        if status not in {"pending", "approved", "rejected", "executed", "failed", "all"}:
            raise HTTPException(400, "bad status")
        with db.tenant_tx(p.tenant_id) as conn:
            if status == "approved":  # approved ones end up executed (or failed)
                rows = [
                    r
                    for r in repo.list_refunds(conn, "all")
                    if r["decided_by"] and r["status"] in {"approved", "executed", "failed"}
                ]
            else:
                rows = repo.list_refunds(conn, status)
        t = db.get_tenant(p.tenant_id)
        out = [_approval_out(r, t["approval_sla_hours"]) for r in rows]
        if status == "pending":
            # A queue is worked oldest-first, and anything past the SLA goes to the top.
            out = sla.queue_order(out)
            observability.APPROVALS_OVERDUE.labels(t["slug"]).set(sum(a["overdue"] for a in out))
        return out

    @app.post("/v1/approvals/{rid}/escalate")
    def escalate(rid: str, body: Decision | None = None, p: Principal = Depends(require("agent"))):
        """Flag a waiting refund request for a manager. Any staff member may escalate; only a
        supervisor or admin can still decide it. Escalating twice is a 409, not a second alert."""
        t = db.get_tenant(p.tenant_id)
        note = body.note if body else None
        with db.tenant_tx(p.tenant_id) as conn:
            row = repo.get_refund(conn, rid, for_update=True)
            if not row or not row["requires_approval"]:
                raise HTTPException(404, "approval not found")
            if row["status"] != "pending":
                raise HTTPException(409, f"already {row['status']}")
            if row["escalated_at"]:
                raise HTTPException(409, "already escalated")
            row = repo.update_refund(
                conn, rid, escalated_at=_now(), escalated_by=p.username, escalation_note=note
            )
            channel = notify.notify_escalation(t, row, p.username, note)
            info = sla.sla_fields(row, t["approval_sla_hours"])
            repo.audit(
                conn,
                p.tenant_id,
                "staff",
                p.username,
                "refund.escalated",
                str(row["conversation_id"]) if row["conversation_id"] else None,
                {
                    "refund_id": rid,
                    "age_hours": info["age_hours"],
                    "overdue": info["overdue"],
                    "note": note,
                    "notified_via": channel,
                },
            )
        observability.REFUND_ESCALATIONS.labels(t["slug"]).inc()
        return _approval_out(row, t["approval_sla_hours"])

    @app.post("/v1/approvals/{rid}/approve")
    def approve(rid: str, body: Decision | None = None, p: Principal = Depends(require("supervisor"))):
        t = db.get_tenant(p.tenant_id)
        with db.tenant_tx(p.tenant_id) as conn:
            row = repo.get_refund(conn, rid, for_update=True)  # RLS: other tenants' ids are simply not found
            if not row or not row["requires_approval"]:
                raise HTTPException(404, "approval not found")
            if row["status"] != "pending":
                raise HTTPException(409, f"already {row['status']}")
            row = repo.update_refund(
                conn,
                rid,
                status="approved",
                decided_by=p.username,
                decided_at=_now(),
                decision_note=(body.note if body else None),
            )
            repo.audit(
                conn,
                p.tenant_id,
                "staff",
                p.username,
                "refund.approved",
                str(row["conversation_id"]) if row["conversation_id"] else None,
                {"refund_id": rid, "amount_cents": row["amount_cents"], "note": body.note if body else None},
            )
            out = execute_refund(
                conn, t, get_integrations(t["store_fixture"]), row, actor=f"staff:{p.username}"
            )
            return _approval_out(out, t["approval_sla_hours"])

    @app.post("/v1/approvals/{rid}/reject")
    def reject(rid: str, body: Decision | None = None, p: Principal = Depends(require("supervisor"))):
        t = db.get_tenant(p.tenant_id)
        with db.tenant_tx(p.tenant_id) as conn:
            row = repo.get_refund(conn, rid, for_update=True)
            if not row or not row["requires_approval"]:
                raise HTTPException(404, "approval not found")
            if row["status"] != "pending":
                raise HTTPException(409, f"already {row['status']}")
            row = repo.update_refund(
                conn,
                rid,
                status="rejected",
                decided_by=p.username,
                decided_at=_now(),
                decision_note=(body.note if body else None),
            )
            repo.audit(
                conn,
                p.tenant_id,
                "staff",
                p.username,
                "refund.rejected",
                str(row["conversation_id"]) if row["conversation_id"] else None,
                {"refund_id": rid, "note": body.note if body else None},
            )
            return _approval_out(row, t["approval_sla_hours"])

    @app.get("/v1/conversations")
    def conversations(p: Principal = Depends(require("agent"))):
        with db.tenant_tx(p.tenant_id) as conn:
            rows = conn.execute(
                """SELECT c.id, c.status, c.channel, c.created_at, c.updated_at,
                          (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                          (SELECT m.content FROM messages m WHERE m.conversation_id = c.id AND m.role = 'assistant'
                           ORDER BY m.id DESC LIMIT 1) AS last
                   FROM conversations c ORDER BY c.updated_at DESC LIMIT 100"""
            ).fetchall()
        out = []
        for r in rows:
            last = r.pop("last")
            r["id"] = str(r["id"])
            r["last_message"] = _text_of(last)[:200] if last else ""
            out.append(r)
        return out

    @app.get("/v1/conversations/{cid}")
    def conversation(cid: uuid.UUID, p: Principal = Depends(require("agent"))):
        with db.tenant_tx(p.tenant_id) as conn:
            c = conn.execute(
                "SELECT id, status, created_at FROM conversations WHERE id = %s", (str(cid),)
            ).fetchone()
            if not c:
                raise HTTPException(404, "conversation not found")
            msgs = conn.execute(
                "SELECT role, content, created_at FROM messages WHERE conversation_id = %s ORDER BY id",
                (str(cid),),
            ).fetchall()
        flat = []
        for m in msgs:
            flat.extend(_flatten(m))
        return {"id": str(c["id"]), "status": c["status"], "created_at": c["created_at"], "messages": flat}

    @app.get("/v1/handoffs")
    def handoffs(p: Principal = Depends(require("agent"))):
        with db.tenant_tx(p.tenant_id) as conn:
            rows = conn.execute(
                "SELECT id, conversation_id, reason, status, created_at FROM handoffs ORDER BY created_at DESC LIMIT 200"
            ).fetchall()
        return [
            {
                **r,
                "id": str(r["id"]),
                "conversation_id": str(r["conversation_id"]) if r["conversation_id"] else None,
            }
            for r in rows
        ]

    @app.get("/v1/audit")
    def audit(limit: int = 200, p: Principal = Depends(require("supervisor"))):
        with db.tenant_tx(p.tenant_id) as conn:
            rows = conn.execute(
                "SELECT id, at, actor_type, actor_id, action, conversation_id, detail FROM audit_events "
                "ORDER BY id DESC LIMIT %s",
                (min(max(limit, 1), 1000),),
            ).fetchall()
        return [
            {**r, "conversation_id": str(r["conversation_id"]) if r["conversation_id"] else None}
            for r in rows
        ]

    def _settings_out(t: dict) -> dict:
        return {
            "auto_refund_limit_cents": t["auto_refund_limit_cents"],
            "currency": t["currency"],
            "max_refunds_per_conversation": t["max_refunds_per_conversation"],
        }

    @app.get("/v1/settings")
    def get_settings_(p: Principal = Depends(require("agent"))):
        return _settings_out(db.get_tenant(p.tenant_id))

    @app.put("/v1/settings")
    def put_settings(body: SettingsIn, p: Principal = Depends(require("admin"))):
        with db.tenant_tx(p.tenant_id) as conn:
            before = conn.execute("SELECT * FROM tenants WHERE id = %s", (p.tenant_id,)).fetchone()
            t = conn.execute(
                "UPDATE tenants SET auto_refund_limit_cents = %s, max_refunds_per_conversation = %s "
                "WHERE id = %s RETURNING *",
                (body.auto_refund_limit_cents, body.max_refunds_per_conversation, p.tenant_id),
            ).fetchone()
            repo.audit(
                conn,
                p.tenant_id,
                "staff",
                p.username,
                "settings.updated",
                None,
                {"before": _settings_out(before), "after": _settings_out(t)},
            )
        return _settings_out(t)

    return app


def _now() -> datetime:
    return datetime.now(UTC)


def _text_of(content: str | list[dict]) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if b.get("type") == "text")


def _flatten(m: dict) -> list[dict]:
    """Turn stored API-shaped messages into simple rows for the console (already redacted)."""
    c, role, at = m["content"], m["role"], m["created_at"]
    if isinstance(c, str):
        mm = re.search(r"<customer_message>\n?(.*?)\n?</customer_message>", c, re.S)
        return [{"role": "user", "content": mm.group(1) if mm else c, "created_at": at}]
    out = []
    for b in c:
        t = b.get("type")
        if t == "text" and b.get("text"):
            out.append({"role": role, "content": b["text"], "created_at": at})
        elif t == "tool_use":
            out.append(
                {
                    "role": "tool",
                    "tool_name": b["name"],
                    "content": "call " + json.dumps(b.get("input", {})),
                    "created_at": at,
                }
            )
        elif t == "tool_result":
            content = b.get("content")
            out.append(
                {
                    "role": "tool",
                    "content": "result " + (content if isinstance(content, str) else str(content))[:1000],
                    "created_at": at,
                }
            )
    return out


app = create_app()
