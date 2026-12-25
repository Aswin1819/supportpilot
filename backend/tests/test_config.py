"""Config matches what infra/terraform/ injects into ECS tasks."""

from __future__ import annotations

from psycopg.conninfo import conninfo_to_dict

from supportpilot.config import Settings


def test_db_url_from_ecs_parts(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_ADMIN_URL", raising=False)
    monkeypatch.setenv("DB_HOST", "db.internal")
    monkeypatch.setenv("DB_USER", "supportpilot_app")
    monkeypatch.setenv("DB_PASSWORD", "p@ss word")
    monkeypatch.setenv("DB_ADMIN_USER", "master")
    monkeypatch.setenv("DB_ADMIN_PASSWORD", "m")
    monkeypatch.setenv("DB_SSLMODE", "verify-full")
    monkeypatch.setenv("OIDC_ISSUER_URL", "https://login.example.com/realms/acme")
    monkeypatch.delenv("OIDC_ISSUER", raising=False)
    s = Settings()
    app = conninfo_to_dict(s.database_url)
    assert app["host"] == "db.internal" and app["password"] == "p@ss word" and app["sslmode"] == "verify-full"
    assert conninfo_to_dict(s.database_admin_url)["user"] == "master"
    assert s.oidc_issuer == "https://login.example.com/realms/acme"
