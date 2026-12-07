"""Bounded evidence packets and append-only GPT result storage.

No model calls, credentials, source mutations or arbitrary SQL are exposed.
A report is model-generated, not an independent verification of its arithmetic.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import uuid
from urllib.parse import urlsplit

from .snapshot_store import decode_snapshot, init_snapshot_table, iter_latest
from .selection import evaluate_profile, init_profiles
from .pricing import NUMERIC_FIELDS

SCHEMA_VERSION = 1
DATASET_SCHEMA_VERSION = 2
DATASET_TTL = timedelta(minutes=15)
MAX_BYTES = 128 * 1024
KINDS = frozenset(("market_research", "product_ranking", "pricing", "margin",
                   "competitor_comparison", "custom_review"))
DECIMAL_RE = re.compile(r"-?[0-9]{1,15}(?:\.[0-9]{1,8})?\Z")
ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,100}\Z")
HASH_RE = re.compile(r"[a-f0-9]{64}\Z")
FIELDS = ("product_id", "name", "price", "currency", "market", "source_kind",
          "evidence_id", "observed_at", "sales_period", "sales",
          "monthly_sales", "demand_eligible")


def _stamp(now):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("aware_clock_required")
    return now.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _json(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
        if len(raw.encode("utf-8")) > MAX_BYTES:
            raise ValueError("payload_too_large")
    except (TypeError, UnicodeError, OverflowError, RecursionError) as exc:
        raise ValueError("invalid_json_payload") from exc
    return raw


def _hash(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _text(value, size):
    if (not isinstance(value, str) or not value.strip() or len(value) > size
            or any(ord(c) < 32 and c not in "\n\t" for c in value)):
        raise ValueError("invalid_text")
    return value


def _match(value, pattern):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("invalid_identifier")
    return value


def _fields(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("invalid_fields")


def _list(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("invalid_list")
    return value


def _kind(value):
    if not isinstance(value, str) or value not in KINDS:
        raise ValueError("unsupported_analysis_type")
    return value


def init_gpt_analysis_tables(conn):
    """Idempotent migration. Source observations remain in existing tables."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intelligence_gpt_datasets (
            fingerprint TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            packet TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intelligence_gpt_analyses (
            analysis_id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL UNIQUE,
            request_hash TEXT NOT NULL,
            dataset_fingerprint TEXT NOT NULL
                REFERENCES intelligence_gpt_datasets(fingerprint),
            analysis_type TEXT NOT NULL,
            created_at TEXT NOT NULL,
            result TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_gpt_analyses_created
        ON intelligence_gpt_analyses(created_at DESC, analysis_id DESC)
    """)


def _project(row, now, *, max_age=timedelta(hours=24)):
    if row is None:
        return None
    item = decode_snapshot(*row, now=now, max_age=max_age)
    if item is None:
        return None
    # Only allowlisted public observation fields. Never export the raw payload,
    # authorization reference, or URL path/query (which may embed credentials).
    data = {key: item[key] for key in FIELDS}
    source = urlsplit(item["source_url"])
    data["source_origin"] = "https://" + source.hostname
    data["freshness"] = ("within_24h" if now - datetime.fromisoformat(item["observed_at"])
                         <= timedelta(hours=24) else "historical")
    return data


def _latest(conn, product_id, now):
    row = conn.execute("""
        SELECT product_id, observed_at, payload FROM intelligence_snapshots
        WHERE product_id=? ORDER BY observed_at DESC LIMIT 1
    """, (product_id,)).fetchone()
    return _project(row, now)



def _history(conn, item, *, as_of, days, limit):
    """Read bounded previous observations, using the original packet's window."""
    window = timedelta(days=days)
    rows = conn.execute("""
        SELECT product_id, observed_at, payload FROM intelligence_snapshots
        WHERE product_id=? AND observed_at>=? AND observed_at<?
        ORDER BY observed_at DESC LIMIT ?
    """, (item["product_id"], _stamp(as_of - window), item["observed_at"], limit + 1)).fetchall()
    points = []
    excluded = 0
    for row in rows[:limit]:
        projected = _project(row, as_of, max_age=window)
        if projected is None:
            excluded += 1
        else:
            points.append(projected)
    return {"days": days, "limit": limit, "points": points, "excluded": excluded,
            "has_more": len(rows) > limit,
            "status": "available" if points else "unavailable"}


def _reviewed_profile(conn, item, *, now):
    row = conn.execute("SELECT payload FROM intelligence_profiles WHERE product_id=?",
                       (item["product_id"],)).fetchone()
    if row is None:
        return {"status": "not_reviewed", "cost": None, "competition": None}
    try:
        profile = json.loads(row[0])
        if not isinstance(profile, dict) or profile.get("product_id") != item["product_id"]:
            raise ValueError("profile_identity_mismatch")
        # Reuse the existing reviewed-profile gate. Its calculated ranking is not
        # sent to the model: GPT receives the original numeric inputs instead.
        evaluate_profile(conn, profile, now=now)
        quote = profile["quote"]
        cost = {"inputs": {key: quote[key] for key in NUMERIC_FIELDS},
                "cost_as_of": _stamp(datetime.fromisoformat(quote["cost_as_of"])),
                "currency": "TWD", "purchase_currency": "CNY",
                "status": "operator_reviewed_scenario_not_actual_profit"}
        competition = {"cohort": profile["cohort"], "comparable_count": profile["comparable_count"],
                       "competition_as_of": _stamp(datetime.fromisoformat(profile["competition_as_of"])),
                       "scope": "operator_reviewed_cohort_not_full_market"}
        # Bind exact stored profile without transmitting arbitrary reference text.
        profile_hash = _hash(_json(profile))
        cost["evidence_id"] = "cost:" + profile_hash
        competition["evidence_id"] = "competition:" + profile_hash
        return {"status": "reviewed_current", "cost": cost, "competition": competition}
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError):
        return {"status": "stale_or_ineligible", "cost": None, "competition": None}


def _enrich(conn, item, *, as_of, now, history_days, history_limit):
    return dict(item, history=_history(conn, item, as_of=as_of, days=history_days,
                                       limit=history_limit),
                reviewed_profile=_reviewed_profile(conn, item, now=now))


def _evidence_ids(item):
    allowed = {item["evidence_id"]}
    allowed.update(point["evidence_id"] for point in item.get("history", {}).get("points", []))
    profile = item.get("reviewed_profile", {})
    for key in ("cost", "competition"):
        if profile.get(key) is not None:
            allowed.add(profile[key]["evidence_id"])
    return allowed


def get_analysis_dataset(conn, *, analysis_type, now, limit=20, offset=0,
                         history_days=30, history_limit=5):
    """Persist the exact evidence packet returned to GPT, with explicit coverage.

    Version 2 includes bounded prior observations and current reviewed profiles.
    Missing data remain unavailable, never inferred or filled with zero.
    """
    _kind(analysis_type)
    stamp = _stamp(now)
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("invalid_limit")
    if type(offset) is not int or not 0 <= offset <= 10000:
        raise ValueError("invalid_offset")
    if type(history_days) is not int or not 1 <= history_days <= 90:
        raise ValueError("invalid_history_days")
    if type(history_limit) is not int or not 1 <= history_limit <= 20:
        raise ValueError("invalid_history_limit")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        init_snapshot_table(conn)
        init_profiles(conn)
        init_gpt_analysis_tables(conn)
        items, total, excluded = [], 0, 0
        for row in iter_latest(conn):
            item = _project(row, now)
            if item is None:
                excluded += 1
                continue
            if offset <= total < offset + limit:
                items.append(_enrich(conn, item, as_of=now, now=now,
                                     history_days=history_days, history_limit=history_limit))
            total += 1
        next_offset = offset + len(items)
        packet = {
            "schema_version": DATASET_SCHEMA_VERSION,
            "analysis_type": analysis_type,
            "created_at": stamp,
            "expires_at": _stamp(now + DATASET_TTL),
            "scope": "latest_eligible_local_sample",
            "status": "available" if items else "unavailable",
            "items": items,
            "coverage": {
                "total": total, "excluded": excluded, "offset": offset,
                "limit": limit,
                "has_more": next_offset < total,
                "next_offset": next_offset if next_offset < total and next_offset <= 10000 else None,
                "history_days": history_days, "history_limit": history_limit,
                "history_included": False, "cost_inputs_included": False,
                "competition_included": False,
                "full_market_coverage": False,
            },
        }
        # Retain a contiguous page and explicitly report byte-budget pagination.
        # Never silently omit individual observations from an included product.
        while True:
            coverage = packet["coverage"]
            next_offset = offset + len(items)
            coverage.update(
                has_more=next_offset < total,
                next_offset=next_offset if next_offset < total and next_offset <= 10000 else None,
                history_included=any(x["history"]["points"] for x in items),
                cost_inputs_included=any(x["reviewed_profile"]["cost"] is not None for x in items),
                competition_included=any(x["reviewed_profile"]["competition"] is not None for x in items),
            )
            try:
                raw = _json(packet)
                break
            except ValueError as exc:
                if str(exc) != "payload_too_large" or len(items) <= 1:
                    raise
                items.pop()
        fingerprint = _hash(raw)
        conn.execute("""
            INSERT OR IGNORE INTO intelligence_gpt_datasets(fingerprint, created_at, packet)
            VALUES (?, ?, ?)
        """, (fingerprint, stamp, raw))
    return dict(packet, dataset_fingerprint=fingerprint)


def _validate_calculation(calc):
    _fields(calc, ("label", "formula", "inputs", "output", "unit"))
    _text(calc["label"], 200)
    _text(calc["formula"], 1000)
    _text(calc["unit"], 50)
    _match(calc["output"], DECIMAL_RE)
    if not _list(calc["inputs"], 30):
        raise ValueError("calculation_inputs_required")
    for item in calc["inputs"]:
        _fields(item, ("label", "value", "unit", "basis"))
        _text(item["label"], 200)
        _match(item["value"], DECIMAL_RE)
        _text(item["unit"], 50)
        if item["basis"] not in ("dataset", "assumption", "derived"):
            raise ValueError("invalid_input_basis")


def _validate_result(result, packet):
    _fields(result, ("schema_version", "summary", "items", "assumptions", "risks"))
    if type(result["schema_version"]) is not int or result["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported_schema_version")
    _text(result["summary"], 4000)
    for key in ("assumptions", "risks"):
        for item in _list(result[key], 30):
            _text(item, 1000)
    available = {item["product_id"]: item for item in packet["items"]}
    seen, ranks = set(), []
    if not _list(result["items"], 50):
        raise ValueError("result_items_required")
    for item in result["items"]:
        _fields(item, ("product_id", "evidence_ids", "rank", "reason",
                       "recommendation", "calculations"))
        pid = _text(item["product_id"], 200)
        if pid not in available or pid in seen:
            raise ValueError("unknown_or_duplicate_product")
        seen.add(pid)
        evidence = _list(item["evidence_ids"], 23)
        if (not all(isinstance(value, str) for value in evidence)
                or len(set(evidence)) != len(evidence)
                or available[pid]["evidence_id"] not in evidence
                or not set(evidence) <= _evidence_ids(available[pid])):
            raise ValueError("evidence_mismatch")
        rank = item["rank"]
        if rank is not None:
            if type(rank) is not int or rank < 1:
                raise ValueError("invalid_rank")
            ranks.append(rank)
        _text(item["reason"], 2000)
        _text(item["recommendation"], 1000)
        for calc in _list(item["calculations"], 20):
            _validate_calculation(calc)
    if ranks and (len(ranks) != len(seen) or sorted(ranks) != list(range(1, len(seen) + 1))):
        raise ValueError("invalid_rank_sequence")
    if packet["analysis_type"] == "product_ranking" and not ranks:
        raise ValueError("ranking_required")


def save_gpt_analysis(conn, *, request_id, dataset_fingerprint, analysis_type, result, now):
    """Validate and append; identical retries return the original analysis ID."""
    _match(request_id, ID_RE)
    _match(dataset_fingerprint, HASH_RE)
    _kind(analysis_type)
    stamp = _stamp(now)
    raw = _json(result)
    request_hash = _hash(_json([dataset_fingerprint, analysis_type, result]))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        init_gpt_analysis_tables(conn)
        prior = conn.execute("""
            SELECT analysis_id, request_hash FROM intelligence_gpt_analyses WHERE request_id=?
        """, (request_id,)).fetchone()
        if prior is not None:
            if prior[1] != request_hash:
                raise ValueError("request_id_conflict")
            return get_gpt_analysis(conn, prior[0])
        row = conn.execute("""
            SELECT packet FROM intelligence_gpt_datasets WHERE fingerprint=?
        """, (dataset_fingerprint,)).fetchone()
        if row is None or _hash(row[0]) != dataset_fingerprint:
            raise ValueError("unknown_dataset")
        packet = json.loads(row[0])
        if packet["analysis_type"] != analysis_type:
            raise ValueError("analysis_type_mismatch")
        if not datetime.fromisoformat(packet["created_at"]) <= now <= datetime.fromisoformat(packet["expires_at"]):
            raise ValueError("stale_dataset")
        if not packet["items"]:
            raise ValueError("empty_dataset")
        version = packet["schema_version"]
        if version not in (1, DATASET_SCHEMA_VERSION):
            raise ValueError("unsupported_schema_version")
        if version == DATASET_SCHEMA_VERSION:
            init_profiles(conn)
        for item in packet["items"]:
            latest = _latest(conn, item["product_id"], now)
            if version == DATASET_SCHEMA_VERSION and latest is not None:
                latest = _enrich(conn, latest,
                                 as_of=datetime.fromisoformat(packet["created_at"]), now=now,
                                 history_days=packet["coverage"]["history_days"],
                                 history_limit=packet["coverage"]["history_limit"])
            if latest != item:
                raise ValueError("dataset_observation_changed")
        _validate_result(result, packet)
        analysis_id = uuid.uuid4().hex
        conn.execute("""
            INSERT INTO intelligence_gpt_analyses
            (analysis_id, request_id, request_hash, dataset_fingerprint,
             analysis_type, created_at, result) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (analysis_id, request_id, request_hash, dataset_fingerprint,
              analysis_type, stamp, raw))
        return get_gpt_analysis(conn, analysis_id)


def get_gpt_analysis(conn, analysis_id):
    _match(analysis_id, ID_RE)
    init_gpt_analysis_tables(conn)
    row = conn.execute("""
        SELECT a.analysis_id, a.analysis_type, a.created_at, a.dataset_fingerprint,
               a.result, d.packet
        FROM intelligence_gpt_analyses a
        JOIN intelligence_gpt_datasets d ON d.fingerprint=a.dataset_fingerprint
        WHERE a.analysis_id=?
    """, (analysis_id,)).fetchone()
    if row is None:
        raise ValueError("analysis_not_found")
    if _hash(row[5]) != row[3]:
        raise ValueError("dataset_integrity_error")
    return {"analysis_id": row[0], "analysis_type": row[1], "created_at": row[2],
            "dataset_fingerprint": row[3], "origin": "gpt_generated",
            "validation_status": "schema_and_evidence_validated",
            "arithmetic_verified": False,
            "result": json.loads(row[4]), "dataset": json.loads(row[5])}


def list_gpt_analyses(conn, *, limit=20, offset=0):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("invalid_limit")
    if type(offset) is not int or not 0 <= offset <= 10000:
        raise ValueError("invalid_offset")
    init_gpt_analysis_tables(conn)
    rows = conn.execute("""
        SELECT analysis_id, analysis_type, created_at, dataset_fingerprint
        FROM intelligence_gpt_analyses
        ORDER BY created_at DESC, analysis_id DESC LIMIT ? OFFSET ?
    """, (limit + 1, offset)).fetchall()
    return {"data": [
        {"analysis_id": row[0], "analysis_type": row[1], "created_at": row[2],
         "dataset_fingerprint": row[3], "origin": "gpt_generated"}
        for row in rows[:limit]
    ], "has_more": len(rows) > limit,
        "next_offset": offset + limit if len(rows) > limit and offset + limit <= 10000 else None}
