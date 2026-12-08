"""Meter Nexscope requests and isolate candidates until an operator decision."""
from datetime import datetime, timezone
import hashlib
import json

from . import nexscope
from .authorized_feed import import_feed
from .provider_registry import ProviderRegistryError as Error, get_data_source
from .source_runs import require_active_run


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS nexscope_budget(
        source_id TEXT PRIMARY KEY, remaining INTEGER NOT NULL CHECK(remaining BETWEEN 0 AND 30))""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS clear_nexscope_budget
        AFTER DELETE ON intelligence_source_schedule BEGIN
        DELETE FROM nexscope_budget WHERE source_id=OLD.source_id; END""")
    conn.execute("""CREATE TABLE IF NOT EXISTS nexscope_review(
        source_id TEXT NOT NULL, evidence_id TEXT NOT NULL, run_id TEXT NOT NULL,
        payload TEXT NOT NULL, decision TEXT CHECK(decision IN ('approve','reject')),
        decided_at TEXT, PRIMARY KEY(source_id,evidence_id))""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS clear_nexscope_candidates
        AFTER DELETE ON intelligence_data_sources BEGIN
        DELETE FROM nexscope_review WHERE source_id=OLD.source_id AND decision IS NULL; END""")


def authorize(conn, sid, calls):
    if type(calls) is not int or not 1 <= calls <= 30:
        raise Error("nexscope_requires_1_to_30_paid_calls")
    if not conn.execute("INSERT OR IGNORE INTO nexscope_budget VALUES (?,?)", (sid, calls)).rowcount:
        raise Error("pause_before_changing_budget", 409)


def consume(conn, sid):
    # Same transaction as the run claim. Never refund an uncertain remote outcome.
    if not conn.execute("""UPDATE nexscope_budget SET remaining=remaining-1
                           WHERE source_id=? AND remaining>0""", (sid,)).rowcount:
        raise Error("nexscope_no_paid_calls", 409)
    conn.execute("""DELETE FROM intelligence_source_schedule WHERE source_id=?
                    AND EXISTS(SELECT 1 FROM nexscope_budget WHERE source_id=? AND remaining=0)""",
                 (sid, sid))


def source_for_review(conn, sid):
    source = get_data_source(conn, sid)
    if (source["provider_key"] != "nexscope" or source["endpoint"] != nexscope.ENDPOINT
            or not source["enabled"] or not source["authorization_attested"]):
        raise Error("nexscope_source_ineligible", 409)
    return source


def stage(conn, sid, run_id, credentials, approved):
    if approved is not True or not run_id:
        raise Error("nexscope_paid_call_not_approved", 403)
    source_for_review(conn, sid)
    require_active_run(conn, sid, run_id)
    query = nexscope.build_query(credentials["keyword"], "TW")
    raw = nexscope.fetch_search(query, key=credentials["api_key"], attested=True, allow_charge=True)
    report = nexscope.qualify_response(raw, now=datetime.now(timezone.utc))
    conn.execute("BEGIN IMMEDIATE")
    require_active_run(conn, sid, run_id)
    source_for_review(conn, sid)
    staged = 0
    for entry in report["candidates"]:
        row = dict(entry["candidate"])
        evidence = row.pop("evidence_id")
        payload = json.dumps(row, sort_keys=True, ensure_ascii=False)
        staged += conn.execute("""INSERT INTO nexscope_review(source_id,evidence_id,run_id,payload)
            VALUES (?,?,?,?) ON CONFLICT(source_id,evidence_id) DO NOTHING""",
            (sid, evidence, run_id, payload)).rowcount
    return dict(source_id=sid, provider_key="nexscope", inserted=0, unchanged=0,
                review=dict(staged=staged, excluded=report["excluded"],
                            qualified=report["qualified"], credits=report["reported_credits"]))


def pending(conn, sid):
    source_for_review(conn, sid)
    rows = conn.execute("""SELECT evidence_id,run_id,payload FROM nexscope_review
                           WHERE source_id=? AND decision IS NULL ORDER BY rowid LIMIT 100""", (sid,))
    return [dict(json.loads(payload), evidence_id=eid, run_id=run) for eid, run, payload in rows]


def decide(conn, sid, body):
    if (set(body) != {"evidence_id", "decision"} or not isinstance(body["evidence_id"], str)
            or body["decision"] not in ("approve", "reject")):
        raise Error("invalid_nexscope_decision")
    eid, decision = body["evidence_id"], body["decision"]
    conn.execute("BEGIN IMMEDIATE")
    source = source_for_review(conn, sid)
    row = conn.execute("""SELECT r.payload FROM nexscope_review r
        JOIN intelligence_data_source_runs s ON r.run_id=s.run_id AND s.source_id=r.source_id
        WHERE r.source_id=? AND r.evidence_id=? AND r.decision IS NULL
          AND s.provider_key='nexscope' AND s.status='success'""", (sid, eid)).fetchone()
    if not row:
        raise Error("candidate_not_pending", 409)
    now = datetime.now(timezone.utc)
    result = {"inserted": 0, "unchanged": 0}
    if decision == "approve":
        digest = hashlib.sha256(row[0].encode()).hexdigest()
        if eid != "nexscope-review:" + digest:
            raise Error("candidate_changed", 409)
        candidate = dict(json.loads(row[0]), evidence_id="nexscope:" + digest)
        try:
            result = import_feed(conn, {"schema_version": 1, "rows": [candidate]}, now=now,
                                 source_kind="licensed_provider", attested=True,
                                 authorization_reference=source["authorization_reference"],
                                 caller_transaction=True)
        except ValueError as exc:
            raise Error("candidate_stale_invalid_or_conflicting", 409) from exc
    conn.execute("""UPDATE nexscope_review SET decision=?,decided_at=?
                    WHERE source_id=? AND evidence_id=?""", (decision, now.isoformat(), sid, eid))
    return dict(result, decision=decision)
