"""Escalation notifications. A stub by default: nothing leaves the machine.

When a waiting refund is escalated, the managers (admin role) of that store should hear
about it. With ESCALATION_WEBHOOK_URL unset (the default, and in tests and demos) the
notification is only logged; the escalation itself is saved and audited either way. Set the
variable to post a small JSON body to a chat or paging webhook you own. The body carries
ids and amounts only, never customer details.
"""

from __future__ import annotations

import httpx

from .config import get_settings
from .money import format_money
from .observability import get_logger

log = get_logger("supportpilot.notify")


def escalation_payload(tenant: dict, row: dict, actor: str, note: str | None) -> dict:
    return {
        "event": "refund.escalated",
        "tenant": tenant["slug"],
        "to_role": "admin",
        "refund_id": str(row["id"]),
        "order": row["order_name"],
        "amount": format_money(row["amount_cents"], row["currency"]),
        "waiting_since": row["requested_at"].isoformat(),
        "escalated_by": actor,
        "note": note,
    }


def notify_escalation(tenant: dict, row: dict, actor: str, note: str | None) -> str:
    """Send (or, by default, only log) an escalation. Returns the channel used. Never raises:
    a failed notification must not undo the escalation, which is already saved."""
    payload = escalation_payload(tenant, row, actor, note)
    url = get_settings().escalation_webhook_url
    if not url:
        log.info("escalation_notification_stub", notice=payload)
        return "log"
    try:
        httpx.post(url, json=payload, timeout=5).raise_for_status()
        return "webhook"
    except httpx.HTTPError as e:
        log.error("escalation_webhook_failed", error=str(e), refund_id=payload["refund_id"])
        return "webhook_failed"
