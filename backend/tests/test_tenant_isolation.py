"""Tenant A must never see or change tenant B's data — enforced by Postgres, not by app code."""

from __future__ import annotations

import psycopg
import pytest

from supportpilot import db, repo

from .conftest import ACME, GLOBEX, auth_header


def _new_conv(tenant):
    with db.tenant_tx(tenant) as conn:
        return repo.create_conversation(conn, tenant, "web")


def test_app_role_cannot_bypass_rls(admin_conn):
    row = admin_conn.execute(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'supportpilot_app'"
    ).fetchone()
    assert row == (False, False)
    forced = admin_conn.execute(
        "SELECT relname FROM pg_class WHERE relforcerowsecurity AND relname IN "
        "('conversations','messages','pii_vault','refunds','handoffs','audit_events')"
    ).fetchall()
    assert len(forced) == 6


def test_tenant_cannot_read_other_tenants_rows():
    acme_conv = _new_conv(ACME)
    globex_conv = _new_conv(GLOBEX)
    with db.tenant_tx(GLOBEX) as conn:
        ids = {str(r["id"]) for r in conn.execute("SELECT id FROM conversations").fetchall()}
        # Even an explicit lookup by primary key returns nothing.
        direct = conn.execute("SELECT id FROM conversations WHERE id = %s", (acme_conv,)).fetchone()
    assert ids == {globex_conv}
    assert direct is None


def test_no_tenant_set_sees_nothing():
    _new_conv(ACME)
    with db.unscoped_tx() as conn:
        assert conn.execute("SELECT count(*) AS n FROM conversations").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM tenants").fetchone()["n"] == 0


def test_cannot_write_into_other_tenant():
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # RLS WITH CHECK violation
        with db.tenant_tx(ACME) as conn:
            conn.execute("INSERT INTO conversations (tenant_id) VALUES (%s)", (GLOBEX,))


def test_cannot_update_other_tenant_rows():
    globex_conv = _new_conv(GLOBEX)
    with db.tenant_tx(ACME) as conn:
        cur = conn.execute("UPDATE conversations SET status = 'closed' WHERE id = %s", (globex_conv,))
        assert cur.rowcount == 0


def test_audit_log_is_append_only():
    with db.tenant_tx(ACME) as conn:
        repo.audit(conn, ACME, "system", "test", "test.event")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.tenant_tx(ACME) as conn:
            conn.execute("DELETE FROM audit_events")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.tenant_tx(ACME) as conn:
            conn.execute("UPDATE audit_events SET action = 'tampered'")


def test_api_supervisor_cannot_touch_other_tenants_approval(chat, client, make_token):
    send = chat("acme")
    send("I want a refund of $250 for order #1003, my email is raj.patel@example.com")
    r = send("yes")
    assert "team lead" in r["reply"]
    acme_sup = make_token("sam", "acme", ["supervisor"])
    pending = client.get("/v1/approvals", headers=auth_header(acme_sup)).json()
    assert len(pending) == 1
    rid = pending[0]["id"]

    bob = make_token("bob", "globex", ["supervisor"])
    assert client.get("/v1/approvals", headers=auth_header(bob)).json() == []
    assert client.post(f"/v1/approvals/{rid}/approve", headers=auth_header(bob), json={}).status_code == 404
    assert client.get(f"/v1/conversations/{send.cid}", headers=auth_header(bob)).status_code == 404
    # and it is still pending for acme
    assert client.get("/v1/approvals", headers=auth_header(acme_sup)).json()[0]["status"] == "pending"


def test_customer_cannot_use_conversation_id_under_another_store(chat, client):
    send = chat("acme")
    send("hello")
    r = client.post(f"/v1/tenants/globex/conversations/{send.cid}/messages", json={"text": "hi"})
    assert r.status_code == 404


def test_store_data_is_per_tenant(chat):
    # Same customer email exists in both stores; each store only sees its own orders.
    acme = chat("acme")("Where is my order #2001? email jane.doe@example.com")
    assert "No order matches" in acme["reply"] or "couldn't" in acme["reply"]
    globex = chat("globex")("Where is my order #2001? email jane.doe@example.com")
    assert "DHL" in globex["reply"]
