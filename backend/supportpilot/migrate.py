"""Apply migrations and seed tenants. Runs as the owner/admin role, never as the app role.

    python -m supportpilot.migrate            # migrate + seed
"""

from __future__ import annotations

import json
from importlib import resources

import psycopg
from psycopg import sql

from .config import get_settings


def ensure_database(admin_url: str) -> None:
    """Create the target database if it does not exist (connects to the `postgres` db)."""
    info = psycopg.conninfo.conninfo_to_dict(admin_url)
    dbname = info.get("dbname", "postgres")
    if dbname == "postgres":
        return
    info["dbname"] = "postgres"
    with psycopg.connect(psycopg.conninfo.make_conninfo(**info), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))


def ensure_app_role(conn: psycopg.Connection, password: str) -> None:
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'supportpilot_app'").fetchone()
    stmt = "ALTER ROLE" if exists else "CREATE ROLE"
    # NOSUPERUSER + NOBYPASSRLS is the whole point: RLS must apply to this role.
    conn.execute(
        sql.SQL(stmt + " supportpilot_app WITH LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD {}").format(
            sql.Literal(password)
        )
    )


def migrate(admin_url: str | None = None, app_password: str | None = None) -> None:
    s = get_settings()
    admin_url = admin_url or s.database_admin_url
    ensure_database(admin_url)
    with psycopg.connect(admin_url, autocommit=True) as conn:
        ensure_app_role(conn, app_password or s.app_db_password)
        for f in sorted(resources.files("supportpilot.migrations").iterdir(), key=lambda p: p.name):
            if f.name.endswith(".sql"):
                conn.execute(f.read_text(encoding="utf-8"))


def seed(admin_url: str | None = None) -> None:
    admin_url = admin_url or get_settings().database_admin_url
    tenants = json.loads(resources.files("supportpilot.data").joinpath("tenants.json").read_text("utf-8"))
    with psycopg.connect(admin_url, autocommit=True) as conn:
        for t in tenants:
            conn.execute(
                """INSERT INTO tenants (id, slug, name, currency, auto_refund_limit_cents,
                                         max_refunds_per_conversation, return_window_days, store_fixture)
                   VALUES (%(id)s, %(slug)s, %(name)s, %(currency)s, %(auto_refund_limit_cents)s,
                           %(max_refunds_per_conversation)s, %(return_window_days)s, %(store_fixture)s)
                   ON CONFLICT (id) DO NOTHING""",
                t,
            )


def main() -> None:
    migrate()
    seed()
    print("migrated + seeded")


if __name__ == "__main__":
    main()
