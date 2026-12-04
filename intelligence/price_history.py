"""Observed price history and sample analytics; never inferred market coverage."""
from datetime import timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext

from .snapshot_store import decode_snapshot, iter_latest

BINS = (
    ("<100", Decimal(100)),
    ("100–199.999999", Decimal(200)),
    ("200–299.999999", Decimal(300)),
    ("300–499.999999", Decimal(500)),
    ("500–999.999999", Decimal(1000)),
    ("≥1000", None),
)


def _validate(now, days, limit, max_limit):
    if now.utcoffset() is None:
        raise ValueError("aware clock required")
    if type(days) is not int or not 1 <= days <= 90:
        raise ValueError("invalid days")
    if type(limit) is not int or not 1 <= limit <= max_limit:
        raise ValueError("invalid limit")
    return timedelta(days=days)


def _stamp(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def product_history(conn, *, product_id, now, days=30, limit=200):
    window = _validate(now, days, limit, 500)
    rows = conn.execute("""
        SELECT product_id, observed_at, payload FROM intelligence_snapshots
        WHERE product_id=? AND observed_at>=? AND observed_at<=?
        ORDER BY observed_at DESC
    """, (product_id, _stamp(now - window), _stamp(now)))
    data, excluded, total = [], 0, 0
    for pid, observed_at, payload in rows:
        item = decode_snapshot(pid, observed_at, payload, now=now, max_age=window)
        if item is None:
            excluded += 1
            continue
        total += 1
        if len(data) < limit:
            data.append(item)
    return {"status": "available" if total else "unavailable", "product_id": product_id,
            "days": days, "total": total, "excluded": excluded, "data": data}


def market_summary(conn, *, now, days=30, limit=100):
    window = _validate(now, days, limit, 200)
    counts = [0] * len(BINS)
    sample_count = excluded = comparable = up = down = unchanged = 0
    changes = []
    low = high = None
    for pid, observed_at, payload in iter_latest(conn):
        item = decode_snapshot(pid, observed_at, payload, now=now)
        if item is None:
            excluded += 1
            continue
        price = Decimal(item["price"])
        sample_count += 1
        low = price if low is None else min(low, price)
        high = price if high is None else max(high, price)
        for index, (_, upper) in enumerate(BINS):
            if upper is None or price < upper:
                counts[index] += 1
                break
        previous = conn.execute("""
            SELECT product_id, observed_at, payload FROM intelligence_snapshots
            WHERE product_id=? AND observed_at<? AND observed_at>=?
            ORDER BY observed_at DESC LIMIT 1
        """, (pid, observed_at, _stamp(now - window))).fetchone()
        if previous is None:
            continue
        old = decode_snapshot(*previous, now=now, max_age=window)
        if old is None:
            continue  # Never skip an invalid immediate predecessor.
        before = Decimal(old["price"])
        comparable += 1
        if price == before:
            unchanged += 1
            continue
        direction = "up" if price > before else "down"
        if direction == "up":
            up += 1
        else:
            down += 1
        with localcontext() as ctx:
            ctx.prec = 60
            delta = price - before
            pct = (delta / before * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if len(changes) < limit:
            changes.append({
                "product_id": pid, "name": item["name"], "price": item["price"],
                "previous_price": old["price"], "direction": direction,
                "change_amount": format(delta, "f"), "change_pct": format(pct, "f"),
                "observed_at": observed_at, "previous_observed_at": old["observed_at"],
                "evidence_id": item["evidence_id"], "previous_evidence_id": old["evidence_id"],
                "source_url": item["source_url"], "previous_source_url": old["source_url"],
            })
    return {
        "status": "available" if sample_count else "unavailable",
        "scope": "operator_reviewed_sample", "currency": "TWD", "days": days,
        "sample_count": sample_count, "excluded": excluded, "comparable_count": comparable,
        "up_count": up, "down_count": down, "unchanged_count": unchanged,
        "uncompared_count": sample_count - comparable,
        "min_price": str(low) if low is not None else None,
        "max_price": str(high) if high is not None else None,
        "distribution": [{"label": label, "count": count} for (label, _), count in zip(BINS, counts)],
        "changes_total": up + down, "changes": changes,
    }
