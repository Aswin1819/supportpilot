"""Approval SLA: how long a refund request may wait for a supervisor (DECISIONS D18).

The customer is told a review "usually takes 1 business day". A request older than the
tenant's `approval_sla_hours` (default 24) is overdue: the console shows an "Overdue" badge
and sorts it first, and any staff member can escalate it to a manager.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

DEFAULT_SLA_HOURS = 24


def sla_fields(row: dict, sla_hours: int | None, now: datetime | None = None) -> dict:
    """SLA facts for one refund row. Only a waiting request can be overdue."""
    now = now or datetime.now(UTC)
    hours = sla_hours or DEFAULT_SLA_HOURS
    requested = row["requested_at"]
    due = requested + timedelta(hours=hours)
    return {
        "sla_hours": hours,
        "due_at": due,
        "age_hours": round((now - requested).total_seconds() / 3600, 1),
        "overdue": row["status"] == "pending" and now > due,
    }


def queue_order(rows: list[dict]) -> list[dict]:
    """Waiting queue order: overdue first, then oldest first (first come, first served)."""
    return sorted(rows, key=lambda r: (not r.get("overdue"), r["requested_at"]))
