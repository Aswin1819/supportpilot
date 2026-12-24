"""Database access with tenant scoping.

The only way application code gets a connection is `tenant_tx(tenant_id)`, which opens a
transaction and sets `app.tenant_id` transaction-locally. Postgres RLS policies then filter
every query. Even a buggy query with no WHERE tenant_id clause cannot read another tenant.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import get_settings

_pool: ConnectionPool | None = None
_lock = threading.Lock()


def get_pool() -> ConnectionPool:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ConnectionPool(
                get_settings().database_url,
                min_size=1,
                max_size=10,
                kwargs={"row_factory": dict_row, "autocommit": False},
                open=True,
            )
        return _pool


def reset_pool() -> None:
    """Used by tests when DATABASE_URL changes."""
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
        _pool = None


@contextmanager
def tenant_tx(tenant_id: uuid.UUID | str) -> Iterator[psycopg.Connection]:
    with get_pool().connection() as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
            yield conn


@contextmanager
def unscoped_tx() -> Iterator[psycopg.Connection]:
    """A transaction with NO tenant set. Under RLS it sees no tenant rows; only usable for
    calling resolve_tenant() and for health checks."""
    with get_pool().connection() as conn:
        with conn.transaction():
            yield conn


def resolve_tenant(slug: str) -> uuid.UUID | None:
    with unscoped_tx() as conn:
        row = conn.execute("SELECT resolve_tenant(%s) AS id", (slug,)).fetchone()
        return row["id"] if row and row["id"] else None


def get_tenant(tenant_id: uuid.UUID | str) -> dict | None:
    with tenant_tx(tenant_id) as conn:
        return conn.execute("SELECT * FROM tenants WHERE id = %s", (str(tenant_id),)).fetchone()
