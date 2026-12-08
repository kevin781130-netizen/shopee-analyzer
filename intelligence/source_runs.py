"""Persistent, credential-free audit history for manual data-source refreshes."""
from datetime import datetime, timedelta, timezone
import re
import uuid


ERROR_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,79}\Z")


def _stamp(value=None):
    value = value or datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware_timestamp_required")
    return value.astimezone(timezone.utc).isoformat()


def init_source_runs_table(conn):
    """Create append-oriented refresh history; never store URLs, payloads or secrets."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intelligence_data_source_runs (
            run_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            provider_key TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
            started_at TEXT NOT NULL,
            completed_at TEXT,
            inserted INTEGER,
            unchanged INTEGER,
            error_code TEXT,
            CHECK (
                (status = 'running' AND completed_at IS NULL
                    AND inserted IS NULL AND unchanged IS NULL AND error_code IS NULL)
                OR
                (status = 'success' AND completed_at IS NOT NULL
                    AND inserted >= 0 AND unchanged >= 0 AND error_code IS NULL)
                OR
                (status = 'failed' AND completed_at IS NOT NULL
                    AND inserted IS NULL AND unchanged IS NULL AND error_code IS NOT NULL)
            )
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_intelligence_source_runs
        ON intelligence_data_source_runs(source_id, started_at DESC)
    """)


RUN_LEASE = timedelta(minutes=5)


class SourceRunConflict(RuntimeError):
    """Another request owns this source or has reclaimed its lease."""


def require_active_run(conn, source_id, run_id, *, now=None):
    """Called under the same write transaction as the snapshot insert."""
    row = conn.execute(
        """SELECT started_at FROM intelligence_data_source_runs
           WHERE run_id=? AND source_id=? AND status='running'""",
        (run_id, source_id),
    ).fetchone()
    if not row or datetime.fromisoformat(row[0]) + RUN_LEASE <= datetime.fromisoformat(_stamp(now)):
        raise SourceRunConflict("source_run_expired")


def start_source_run(conn, source_id, provider_key, *, now=None):
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("source_id_required")
    if not isinstance(provider_key, str) or not provider_key.strip():
        raise ValueError("provider_key_required")
    run_id = uuid.uuid4().hex
    init_source_runs_table(conn)
    with conn:
        # Serialize only claim/recovery, never hold a writer during HTTP.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        stamp = _stamp(now)
        cutoff = datetime.fromisoformat(stamp) - RUN_LEASE
        active = conn.execute(
            """SELECT run_id, started_at FROM intelligence_data_source_runs
               WHERE source_id=? AND status='running'""", (source_id,)
        ).fetchall()
        for owner, started in active:
            if datetime.fromisoformat(started) > cutoff:
                raise SourceRunConflict("source_refresh_in_progress")
            conn.execute(
                """UPDATE intelligence_data_source_runs
                   SET status='failed', completed_at=?, error_code='source_run_expired'
                   WHERE run_id=? AND status='running'""", (stamp, owner)
            )
        conn.execute(
            """INSERT INTO intelligence_data_source_runs
               (run_id, source_id, provider_key, status, started_at)
               VALUES (?, ?, ?, 'running', ?)""",
            (run_id, source_id, provider_key, stamp),
        )
    return run_id


def finish_source_run(
    conn,
    run_id,
    *,
    status,
    now=None,
    inserted=None,
    unchanged=None,
    error_code=None,
):
    if status not in ("success", "failed"):
        raise ValueError("invalid_run_status")
    if status == "success":
        if (type(inserted) is not int or inserted < 0
                or type(unchanged) is not int or unchanged < 0
                or error_code is not None):
            raise ValueError("invalid_success_result")
    else:
        if (inserted is not None or unchanged is not None
                or not isinstance(error_code, str)
                or not ERROR_CODE_RE.fullmatch(error_code)):
            raise ValueError("invalid_failure_result")
    init_source_runs_table(conn)
    with conn:
        cursor = conn.execute(
            """UPDATE intelligence_data_source_runs
               SET status = ?, completed_at = ?, inserted = ?, unchanged = ?,
                   error_code = ?
               WHERE run_id = ? AND status = 'running'""",
            (status, _stamp(now), inserted, unchanged, error_code, run_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("source_run_not_found_or_already_finished")
    return get_source_run(conn, run_id)


def get_source_run(conn, run_id):
    init_source_runs_table(conn)
    cursor = conn.execute(
        """SELECT run_id, source_id, provider_key, status, started_at,
                  completed_at, inserted, unchanged, error_code
           FROM intelligence_data_source_runs WHERE run_id = ?""",
        (run_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return dict(zip((column[0] for column in cursor.description), row))


def list_source_runs(conn, source_id, *, limit=50):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid_run_limit")
    init_source_runs_table(conn)
    cursor = conn.execute(
        """SELECT run_id, source_id, provider_key, status, started_at,
                  completed_at, inserted, unchanged, error_code
           FROM intelligence_data_source_runs
           WHERE source_id = ? ORDER BY started_at DESC, run_id DESC LIMIT ?""",
        (source_id, limit),
    )
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]
