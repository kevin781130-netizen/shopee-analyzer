"""Append-only trusted snapshot boundary; no public HTTP write endpoint."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .data_gate import assess_snapshot


def init_snapshot_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intelligence_snapshots (
            product_id TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY (product_id, observed_at)
        )
    """)


def normalize_verified_snapshot(record, *, now):
    """Validate and normalize without touching SQLite."""
    result = assess_snapshot(record, now=now)
    if not result.price_eligible:
        raise ValueError(", ".join(result.reasons))
    name = record.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("missing_product_name")
    period = record.get("sales_period")
    sales = record.get("sales")
    if period not in ("30d", "lifetime", "unknown"):
        raise ValueError("invalid_sales_period")
    if period == "unknown":
        if sales is not None:
            raise ValueError("unknown_sales_period_requires_null")
    elif type(sales) is not int or not 0 <= sales <= 2**63 - 1:
        raise ValueError("invalid_sales")
    product_id = record["product_id"].strip()
    observed_at = record["observed_at"].astimezone(timezone.utc).isoformat(timespec="microseconds")
    payload = {
        "product_id": product_id, "name": name.strip(),
        "market": "tw", "currency": "TWD",
        "price": str(Decimal(record["price"])),
        "source_kind": record["source_kind"],
        "source_url": record["source_url"],
        "evidence_id": record["evidence_id"],
        "source_authorized": True, "evidence_verified": True, "is_demo": False,
        "observed_at": observed_at, "sales_period": period, "sales": sales,
    }
    if record["source_kind"] != "manual":
        ref = record.get("authorization_reference")
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("missing_authorization_reference")
        payload["authorization_reference"] = ref.strip()
    return payload


def record_verified_snapshot(conn, record, *, now):
    """Append a snapshot from the trusted ingress boundary."""
    payload = normalize_verified_snapshot(record, now=now)
    conn.execute(
        "INSERT INTO intelligence_snapshots(product_id, observed_at, payload) VALUES (?, ?, ?)",
        (payload["product_id"], payload["observed_at"], json.dumps(payload, ensure_ascii=False)),
    )
    return payload


def decode_snapshot(product_id, observed_at, payload, *, now, max_age=timedelta(hours=24)):
    """Single trust check for current and historical readers."""
    try:
        item = json.loads(payload)
        if not isinstance(item, dict) or item["product_id"] != product_id or item["observed_at"] != observed_at:
            return None
        observed = datetime.fromisoformat(observed_at)
        if observed.utcoffset() is None or observed.astimezone(timezone.utc).isoformat(timespec="microseconds") != observed_at:
            return None
        result = assess_snapshot(dict(item, observed_at=observed), now=now, max_age=max_age)
        if not result.price_eligible or not isinstance(item["name"], str) or not item["name"].strip():
            return None
        period, sales = item["sales_period"], item["sales"]
        if period not in ("30d", "lifetime", "unknown"):
            return None
        if period == "unknown":
            if sales is not None:
                return None
        elif type(sales) is not int or not 0 <= sales <= 2**63 - 1:
            return None
        if item["source_kind"] != "manual" and (not isinstance(item.get("authorization_reference"), str) or not item["authorization_reference"].strip()):
            return None
        return {
            "authorization_reference": item.get("authorization_reference"),
            "product_id": product_id, "name": item["name"], "price": str(Decimal(item["price"])),
            "currency": item["currency"], "market": item["market"],
            "source_kind": item["source_kind"], "source_url": item["source_url"],
            "evidence_id": item["evidence_id"], "observed_at": observed_at,
            "sales_period": period, "sales": sales,
            "monthly_sales": sales if result.demand_eligible else None,
            "demand_eligible": result.demand_eligible,
            "recommendation_status": "unavailable",
        }
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return None


def iter_latest(conn):
    return conn.execute("""
        SELECT s.product_id, s.observed_at, s.payload
        FROM intelligence_snapshots s
        WHERE NOT EXISTS (
            SELECT 1 FROM intelligence_snapshots newer
            WHERE newer.product_id = s.product_id AND newer.observed_at > s.observed_at
        )
        ORDER BY s.observed_at DESC, s.product_id
    """)


def latest_prices(conn, *, now, limit=100):
    """Only the latest observation for each item is eligible; never fall back."""
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("invalid_limit")
    data, excluded, total = [], 0, 0
    for product_id, observed_at, payload in iter_latest(conn):
        item = decode_snapshot(product_id, observed_at, payload, now=now)
        if item is None:
            excluded += 1
            continue
        total += 1
        if len(data) < limit:
            data.append(item)
    return {"status": "available" if total else "unavailable",
            "total": total, "excluded": excluded, "data": data}
