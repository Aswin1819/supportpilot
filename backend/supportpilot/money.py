"""Money in minor units, for every currency, not just the ones with cents.

All amounts in SupportPilot are integers in the currency's *minor unit*, exactly as Stripe
stores them. The column names say `_cents` for history, but the unit depends on the currency:

    USD 45.50    -> 4550   (2 decimals: cents)
    JPY 1,500    -> 1500   (0 decimals: yen has no smaller unit)
    KWD 1.250    -> 1250   (3 decimals: fils)

Treating every currency as having cents is the classic bug: a ¥1,500 order shown as ¥15.00,
or a refund of "1500" yen sent to Stripe as 150000 (100x too much).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

# ISO 4217 currencies with no minor unit (the ones Stripe calls "zero-decimal").
ZERO_DECIMAL = {
    "bif", "clp", "djf", "gnf", "isk", "jpy", "kmf", "krw", "mga",
    "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf",
}  # fmt: skip
# ISO 4217 currencies priced in thousandths (1 dinar = 1000 fils).
THREE_DECIMAL = {"bhd", "iqd", "jod", "kwd", "lyd", "omr", "tnd"}
# Stripe accepts three-decimal amounts only in steps of 10 (the last digit must be 0).
STRIPE_STEP = {c: 10 for c in THREE_DECIMAL}

DOLLAR_SIGN = {"usd", "cad", "aud"}

# Demo exchange rates for converting a tenant's limit (configured in USD cents) into the
# order's currency. A real deployment would store the limit per currency or use a rate feed.
FX_FROM_USD = {
    "usd": 1.0, "cad": 1.36, "aud": 1.52, "eur": 0.92, "gbp": 0.79,
    "jpy": 157.0, "krw": 1450.0, "kwd": 0.31, "bhd": 0.38,
}  # fmt: skip

MAX_MAJOR_UNITS = Decimal(1_000_000)  # sanity bound; real limits come from the order and tenant

_THOUSANDS = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$")
_SYMBOLS = "$¥₩€£"


def exponent(currency: str | None) -> int:
    """Decimal places the currency is priced in: 0 (yen, won), 3 (dinar), otherwise 2."""
    cur = (currency or "usd").lower()
    return 0 if cur in ZERO_DECIMAL else 3 if cur in THREE_DECIMAL else 2


def to_minor(amount: Any, currency: str = "usd") -> int:
    """Parse an amount in major units ("45", 45.5, "$45.00", "1,250.50", "¥1,500") into exact
    minor units for `currency`.

    Raises ValueError instead of guessing: a decimal comma ("45,50" would otherwise read as
    4,550), more decimals than the currency has ("19.999" dollars, "1500.5" yen), steps
    Stripe would refuse (KWD 1.255), booleans and non-numbers. Decimal, not float, so 0.29 is
    29 cents, not 28."""
    if isinstance(amount, bool):
        raise ValueError("amount must be a number")
    cur = (currency or "usd").lower()
    if isinstance(amount, str):
        amount = amount.strip().lstrip(_SYMBOLS).strip()
        if amount[-3:].lower() == cur:  # "1500 JPY"
            amount = amount[:-3].strip()
        if "," in amount:
            if not _THOUSANDS.match(amount):
                raise ValueError("ambiguous comma in amount")
            amount = amount.replace(",", "")
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        raise ValueError("amount must be a number") from None
    if not value.is_finite() or abs(value) > MAX_MAJOR_UNITS * Decimal(FX_FROM_USD.get(cur, 1.0)):
        raise ValueError("amount out of range")
    minor = value.scaleb(exponent(cur))
    if minor != minor.to_integral_value():
        places = exponent(cur)
        raise ValueError(
            f"{cur.upper()} amounts have no decimals"
            if places == 0
            else f"amount has more than {places} decimals"
        )
    minor_int = int(minor)
    if minor_int % STRIPE_STEP.get(cur, 1):
        raise ValueError(f"{cur.upper()} amounts must be in steps of 0.01")
    return minor_int


def from_decimal_string(price: str | int | float, currency: str) -> int:
    """Provider price strings ("59.99", "1500", "1.250") to minor units, without float maths."""
    return int(Decimal(str(price)).scaleb(exponent(currency)).to_integral_value())


def format_money(minor: int, currency: str) -> str:
    """Display minor units: "$45.00", "1,500 JPY", "1.250 KWD", "45.00 EUR"."""
    cur = (currency or "usd").lower()
    places = exponent(cur)
    major = Decimal(minor).scaleb(-places)
    text = f"{major:,.{places}f}"
    return f"${text}" if cur in DOLLAR_SIGN else f"{text} {cur.upper()}"


def convert_from_usd_cents(usd_cents: int, currency: str) -> int:
    """A USD-cent amount (e.g. the tenant's auto-refund limit) in `currency`'s minor units.
    Rounded down, so a converted limit is never more generous than the configured one."""
    cur = (currency or "usd").lower()
    major = Decimal(usd_cents) / 100 * Decimal(str(FX_FROM_USD.get(cur, 1.0)))
    minor = int(major.scaleb(exponent(cur)))  # int() truncates toward zero
    step = STRIPE_STEP.get(cur, 1)
    return minor - minor % step
