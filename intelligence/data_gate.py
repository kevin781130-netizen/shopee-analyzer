"""Fail-closed Taiwan market snapshot eligibility rules.

This module checks an input contract, not the authenticity of evidence.
The evidence_verified and source_authorized flags must be supplied by a
trusted verification boundary, never accepted directly from public clients.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

ALLOWED_SOURCES = frozenset({"authorized_api", "licensed_provider", "manual"})


@dataclass(frozen=True)
class GateResult:
    price_eligible: bool
    demand_eligible: bool
    reasons: tuple[str, ...]


def _aware(value):
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _https_url(value):
    if not _nonempty(value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == "https" and bool(url.hostname) and url.username is None and url.password is None
    except ValueError:
        return False


def _positive_price(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        return False
    try:
        price = Decimal(value)
        return (price.is_finite() and 0 < price <= Decimal('9999999999.999999')
                and price.as_tuple().exponent >= -6)
    except (InvalidOperation, ValueError):
        return False


def assess_snapshot(record, *, now, max_age=timedelta(hours=24)):
    """Check a normalized mapping; caller supplies an aware clock."""
    if not _aware(now) or not isinstance(max_age, timedelta) or max_age <= timedelta(0):
        raise ValueError("aware now and positive max_age required")
    reasons = []
    if record.get("market") != "tw" or record.get("currency") != "TWD":
        reasons.append("unsupported_market_currency")
    if not _nonempty(record.get("product_id")):
        reasons.append("missing_product_id")
    if not _positive_price(record.get("price")):
        reasons.append("invalid_price")
    kind = record.get("source_kind")
    if not isinstance(kind, str) or kind not in ALLOWED_SOURCES or record.get("source_authorized") is not True:
        reasons.append("source_not_authorized")
    if not _https_url(record.get("source_url")) or not _nonempty(record.get("evidence_id")):
        reasons.append("missing_provenance")
    if record.get("evidence_verified") is not True:
        reasons.append("evidence_unverified")
    if record.get("is_demo") is not False:
        reasons.append("demo_or_unknown")
    observed = record.get("observed_at")
    if not _aware(observed):
        reasons.append("invalid_observed_at")
    elif observed > now:
        reasons.append("future_observation")
    elif now - observed > max_age:
        reasons.append("stale_observation")
    price_eligible = not reasons
    sales = record.get("sales")
    if record.get("sales_period") != "30d":
        reasons.append("monthly_sales_unavailable")
    elif type(sales) is not int or sales < 0:
        reasons.append("invalid_monthly_sales")
    return GateResult(price_eligible, not reasons, tuple(reasons))
