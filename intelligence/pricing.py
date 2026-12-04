"""Explicit per-order TWD scenario pricing; not verified market profit."""
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP, localcontext
import re

MONEY_FIELDS = (
    "purchase_price_cny", "inbound_shipping", "outbound_shipping",
    "packaging", "fixed_order_fee", "ad_cost", "return_reserve", "other_cost",
)
RATE_FIELDS = ("platform_fee_pct", "payment_fee_pct", "tax_pct")
NUMERIC_FIELDS = ("sale_price", "fx_twd_per_cny", *MONEY_FIELDS, *RATE_FIELDS, "target_margin_pct")
FIELDS = frozenset((*NUMERIC_FIELDS, "cost_reference", "cost_as_of"))
HUNDRED = Decimal("100")
CENT = Decimal("0.01")
ONE = Decimal(1)
ZERO = Decimal(0)
# Limit precision and magnitude; reject floats, exponents, booleans and NaN.
DECIMAL_RE = re.compile(r"[0-9]{1,10}(?:\.[0-9]{1,6})?\Z")


def _number(value, field):
    if not isinstance(value, str) or not DECIMAL_RE.fullmatch(value):
        raise ValueError(f"{field}: decimal string required (max 10 integer and 6 fractional digits)")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{field}: invalid decimal") from exc
    if not result.is_finite():
        raise ValueError(f"{field}: invalid decimal")
    return result


def _money(value):
    return format(value.quantize(CENT, rounding=ROUND_HALF_UP), "f")


def calculate_quote(body, *, now):
    """Calculate an operator-supplied scenario, with conservative whole-TWD target."""
    if not isinstance(body, dict) or set(body) != FIELDS:
        raise ValueError("missing or unexpected pricing fields")
    ref = body["cost_reference"]
    if not isinstance(ref, str) or not ref.strip() or len(ref) > 500:
        raise ValueError("cost_reference required")
    try:
        observed = datetime.fromisoformat(body["cost_as_of"])
        if observed.utcoffset() is None or now.utcoffset() is None or observed > now:
            raise ValueError("invalid cost_as_of")
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("cost_as_of must be an ISO timestamp with offset, not in the future") from exc
    v = {field: _number(body[field], field) for field in NUMERIC_FIELDS}
    if v["sale_price"] <= ZERO or v["fx_twd_per_cny"] <= ZERO:
        raise ValueError("sale_price and fx_twd_per_cny must be positive")
    if v["sale_price"] != v["sale_price"].quantize(CENT):
        raise ValueError("sale_price must have at most two effective decimal places")
    with localcontext() as ctx:
        ctx.prec = 60
        rate = sum((v[key] for key in RATE_FIELDS), ZERO) / HUNDRED
        target = v["target_margin_pct"] / HUNDRED
        if rate + target >= ONE:
            raise ValueError("combined percentage fees and target margin must be below 100%")
        purchase = v["purchase_price_cny"] * v["fx_twd_per_cny"]
        landed = purchase + v["inbound_shipping"]
        fixed = purchase + sum((v[key] for key in MONEY_FIELDS if key != "purchase_price_cny"), ZERO)
        variable = v["sale_price"] * rate
        total = fixed + variable
        profit = v["sale_price"] - total
        margin = profit / v["sale_price"] * HUNDRED

        def required_price(wanted_margin):
            # Rounded up to whole TWD; minimum positive listing price.
            denominator = ONE - rate - wanted_margin
            price = max(ONE, (fixed / denominator).to_integral_value(rounding=ROUND_CEILING))
            # Verify the exact inequality rather than trusting rounded division.
            if price * denominator < fixed:
                price += ONE
            return format(price, "f")

        return {
            "status": "estimate", "currency": "TWD",
            "cost_reference": ref.strip(), "cost_as_of": observed.isoformat(),
            "sale_price": _money(v["sale_price"]),
            "landed_purchase_cost": _money(landed),
            "fixed_cost": _money(fixed), "variable_fees": _money(variable),
            "total_cost": _money(total), "net_profit": _money(profit),
            "margin_pct": _money(margin), "break_even_price": required_price(ZERO),
            "target_price": required_price(target),
            "target_margin_pct": format(v["target_margin_pct"], "f"),
            "combined_fee_pct": format(rate * HUNDRED, "f"),
            "inputs": {key: format(value, "f") for key, value in v.items()},
            "meets_target_margin": profit >= v["sale_price"] * target,
            "recommendation_status": "unavailable",
            "assumptions": [
                "One unit per completed order; all non-purchase costs expressed in TWD.",
                "All percentage fees are additive and applied to the same sale price.",
                "Return reserve is expected loss per completed order, not a return-rate calculation.",
                "Amounts shown rounded to cents; required listing prices rounded up to whole TWD.",
                "User-supplied scenario only; evidence, fees and tax treatment not independently verified.",
            ],
        }
