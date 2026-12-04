"""Rule-based same-cohort research ranking using reviewed local profiles."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from .pricing import calculate_quote, FIELDS as QUOTE_FIELDS
from .snapshot_store import decode_snapshot

PROFILE_FIELDS = {"product_id", "cohort", "comparable_count", "competition_reference",
                  "competition_as_of", "snapshot_evidence_id", "snapshot_observed_at", "quote"}
WINDOW = timedelta(hours=24)
POLICY = {"demand_weight": 40, "margin_weight": 40, "competition_weight": 20,
          "sales_cap": 500, "margin_cap_pct": 40, "competition_cap": 100,
          "minimum_monthly_sales": 1}


def init_profiles(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intelligence_profiles (
            product_id TEXT PRIMARY KEY, payload TEXT NOT NULL
        )
    """)


def _text(value, maxlen):
    return isinstance(value, str) and 0 < len(value.strip()) <= maxlen and value == value.strip()


def _fresh(value, now):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None or not timedelta(0) <= now - stamp <= WINDOW:
        raise ValueError("stale_or_invalid_evidence_time")
    return stamp


def _latest(conn, pid, now):
    row = conn.execute("""
        SELECT product_id, observed_at, payload FROM intelligence_snapshots
        WHERE product_id=? ORDER BY observed_at DESC LIMIT 1
    """, (pid,)).fetchone()
    return decode_snapshot(*row, now=now) if row else None


def evaluate_profile(conn, profile, *, now):
    if not isinstance(profile, dict) or set(profile) != PROFILE_FIELDS:
        raise ValueError("invalid_profile_fields")
    for key, bound in (("product_id", 200), ("cohort", 100), ("competition_reference", 500),
                       ("snapshot_evidence_id", 500)):
        if not _text(profile[key], bound):
            raise ValueError("invalid_" + key)
    count = profile["comparable_count"]
    if type(count) is not int or not 0 <= count <= 2**31 - 1:
        raise ValueError("invalid_comparable_count")
    _fresh(profile["competition_as_of"], now)
    snapshot = _latest(conn, profile["product_id"], now)
    if snapshot is None or not snapshot["demand_eligible"]:
        raise ValueError("fresh_30d_sales_required")
    if snapshot["monthly_sales"] < POLICY["minimum_monthly_sales"]:
        raise ValueError("no_observed_demand")
    if (snapshot["evidence_id"] != profile["snapshot_evidence_id"]
            or datetime.fromisoformat(snapshot["observed_at"]) != _fresh(profile["snapshot_observed_at"], now)):
        raise ValueError("snapshot_changed_review_required")
    quote_input = profile["quote"]
    if not isinstance(quote_input, dict) or set(quote_input) != QUOTE_FIELDS:
        raise ValueError("invalid_cost_fields")
    _fresh(quote_input["cost_as_of"], now)
    quote = calculate_quote(quote_input, now=now)
    if Decimal(quote["sale_price"]) != Decimal(snapshot["price"]):
        raise ValueError("scenario_price_must_match_observed_price")
    if not quote["meets_target_margin"] or Decimal(quote["net_profit"]) <= 0:
        raise ValueError("target_margin_not_met")
    sales = snapshot["monthly_sales"]
    margin = Decimal(quote["margin_pct"])
    demand_score = Decimal(min(sales, 500)) * 40 / 500
    margin_score = min(margin, Decimal(40)) * 40 / 40
    competition_score = Decimal(100 - min(count, 100)) * 20 / 100
    score = demand_score + margin_score + competition_score
    return {
        "product_id": snapshot["product_id"], "name": snapshot["name"],
        "cohort": profile["cohort"], "score": str(score.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)),
        "score_components": {"demand": str(demand_score), "margin": str(margin_score),
                             "competition": str(competition_score)},
        "monthly_sales": sales, "comparable_count": count,
        "price": snapshot["price"], "margin_pct": quote["margin_pct"],
        "net_profit": quote["net_profit"], "target_price": quote["target_price"],
        "observed_at": snapshot["observed_at"], "evidence_id": snapshot["evidence_id"],
        "source_url": snapshot["source_url"], "cost_reference": quote["cost_reference"],
        "cost_as_of": quote["cost_as_of"], "competition_reference": profile["competition_reference"],
        "competition_as_of": profile["competition_as_of"],
        "recommendation_status": "research_candidate",
    }


def import_profiles(conn, rows, *, now, attested):
    if attested is not True or not isinstance(rows, list) or not rows:
        raise ValueError("reviewed nonempty profile array required")
    with conn:
        init_profiles(conn)
        seen = set()
        for row in rows:
            evaluate_profile(conn, row, now=now)
            pid = row["product_id"]
            if pid in seen:
                raise ValueError("duplicate product profile")
            seen.add(pid)
            conn.execute("INSERT INTO intelligence_profiles(product_id,payload) VALUES (?,?) "
                         "ON CONFLICT(product_id) DO UPDATE SET payload=excluded.payload",
                         (pid, json.dumps(row, ensure_ascii=False)))
    return len(rows)


def rank_products(conn, *, cohort, now, limit=20):
    if not _text(cohort, 100) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid cohort or limit")
    ranked, excluded = [], 0
    for pid, payload in conn.execute("SELECT product_id,payload FROM intelligence_profiles"):
        try:
            profile = json.loads(payload)
            if not isinstance(profile, dict) or profile.get("product_id") != pid:
                continue
            if profile.get("cohort") != cohort:
                continue
            ranked.append(evaluate_profile(conn, profile, now=now))
        except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError):
            excluded += 1
    ranked.sort(key=lambda x: (-Decimal(x["score"]), -Decimal(x["net_profit"]), x["product_id"]))
    data = [dict(x, rank=i+1) for i,x in enumerate(ranked[:limit])]
    return {"status": "available" if ranked else "unavailable", "cohort": cohort,
            "scope": "operator_reviewed_same_cohort", "policy": dict(POLICY),
            "total": len(ranked), "excluded": excluded, "data": data}
