"""Test fixtures: a real Postgres (RLS can't be faked), offline LLM, emulated Shopify/Stripe.

Postgres resolution order:
1. TEST_DATABASE_ADMIN_URL (CI uses a postgres service container)
2. the local dev Postgres on 127.0.0.1:5504 if it is running (scripts/dev.py pg)
3. a throwaway embedded Postgres via the `pgserver` wheel
A dedicated database `supportpilot_test` is dropped and recreated per test session.
"""

from __future__ import annotations

import os
import socket
import tempfile
import time
import uuid

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from psycopg import sql

ACME = "11111111-1111-4111-8111-111111111111"
GLOBEX = "22222222-2222-4222-8222-222222222222"
ISSUER = "http://localhost:8304/realms/supportpilot"


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _admin_base_url() -> str:
    if os.getenv("TEST_DATABASE_ADMIN_URL"):
        return os.environ["TEST_DATABASE_ADMIN_URL"]
    if _port_open(5504):
        return "postgresql://postgres:postgres@127.0.0.1:5504/supportpilot_test"
    import pgserver

    srv = pgserver.get_server(tempfile.mkdtemp(prefix="sp-pg-"), cleanup_mode="stop")
    info = psycopg.conninfo.conninfo_to_dict(srv.get_uri())
    info["dbname"] = "supportpilot_test"
    return psycopg.conninfo.make_conninfo(**info)


@pytest.fixture(scope="session", autouse=True)
def database():
    admin = _admin_base_url()
    info = psycopg.conninfo.conninfo_to_dict(admin)
    dbname = info["dbname"]
    root = psycopg.conninfo.make_conninfo(**{**info, "dbname": "postgres"})
    with psycopg.connect(root, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(dbname)))
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    app_info = {**info, "user": "supportpilot_app", "password": "supportpilot_app_test"}
    os.environ.update(
        {
            "DATABASE_ADMIN_URL": admin,
            "DATABASE_URL": psycopg.conninfo.make_conninfo(**app_info),
            "APP_DB_PASSWORD": "supportpilot_app_test",
            "LLM_PROVIDER": "fake",
            "OIDC_ISSUER": ISSUER,
            "CHAOS_ENABLED": "false",
            "LOG_LEVEL": "WARNING",
        }
    )
    for k in ("SHOPIFY_SHOP_DOMAIN", "SHOPIFY_ACCESS_TOKEN", "STRIPE_SECRET_KEY", "ANTHROPIC_API_KEY"):
        os.environ.pop(k, None)
    from supportpilot import db
    from supportpilot.config import get_settings

    get_settings.cache_clear()
    db.reset_pool()
    from supportpilot.migrate import migrate, seed

    migrate(admin, "supportpilot_app_test")
    seed(admin)
    yield admin
    db.reset_pool()


@pytest.fixture(autouse=True)
def clean(database):
    """Fresh tenant data, fresh emulators (Stripe balances) and breakers for every test."""
    with psycopg.connect(database, autocommit=True) as c:
        c.execute("TRUNCATE audit_events, handoffs, refunds, pii_vault, messages, conversations")
        c.execute(
            "UPDATE tenants SET auto_refund_limit_cents = CASE slug WHEN 'acme' THEN 10000 ELSE 5000 END, "
            "max_refunds_per_conversation = 1"
        )
    from supportpilot.integrations.adapters import clear_integrations

    clear_integrations()
    yield


@pytest.fixture
def admin_conn(database):
    with psycopg.connect(database, autocommit=True) as c:
        yield c


# ---------------------------------------------------------------- auth
@pytest.fixture(scope="session")
def signing_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    from supportpilot import auth

    auth.set_key_resolver(lambda _token: key.public_key())
    return key


@pytest.fixture
def make_token(signing_key):
    def _make(
        username="sam", tenant="acme", roles=("supervisor",), aud="supportpilot-api", iss=ISSUER, exp_in=600
    ):
        now = int(time.time())
        claims = {
            "iss": iss,
            "sub": str(uuid.uuid4()),
            "aud": aud,
            "iat": now,
            "exp": now + exp_in,
            "preferred_username": username,
            "name": username.title(),
            "email": f"{username}@{tenant}.test",
            "realm_access": {"roles": list(roles)},
        }
        if tenant:
            claims["tenant"] = tenant
        return jwt.encode(claims, signing_key, algorithm="RS256")

    return _make


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from supportpilot.api import app, set_llm_client
    from supportpilot.llm.fake import FakeLLM

    set_llm_client(FakeLLM())
    with TestClient(app) as c:
        yield c


@pytest.fixture
def chat(client):
    """chat('acme') -> send(text) helper bound to a new conversation."""

    def _start(slug="acme"):
        cid = client.post(f"/v1/tenants/{slug}/conversations").json()["conversation_id"]

        def send(text):
            r = client.post(f"/v1/tenants/{slug}/conversations/{cid}/messages", json={"text": text})
            assert r.status_code == 200, r.text
            return r.json()

        send.cid = cid
        return send

    return _start


def auth_header(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
