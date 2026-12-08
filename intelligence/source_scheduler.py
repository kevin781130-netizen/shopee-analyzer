"""One local polling loop. SQLite owns all scheduling and retry state."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
from urllib.error import HTTPError

LOG = logging.getLogger(__name__)
BACKOFF = (60, 120, 240)


def init_schedule(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS intelligence_source_schedule (
        source_id TEXT PRIMARY KEY, due INTEGER NOT NULL,
        retries INTEGER NOT NULL DEFAULT 0)""")
    for event, condition in (("DELETE", ""), ("UPDATE OF enabled", "WHEN NEW.enabled=0")):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS clear_schedule_{event.split()[0]}
            AFTER {event} ON intelligence_data_sources {condition}
            BEGIN DELETE FROM intelligence_source_schedule WHERE source_id=OLD.source_id; END""")


def configure(conn, source, enabled, now):
    sid = source["source_id"]
    if enabled:
        conn.execute("""INSERT OR IGNORE INTO intelligence_source_schedule(source_id,due)
                        VALUES (?,?)""", (sid, int(now.timestamp()) + source["interval_minutes"] * 60))
    else:
        conn.execute("DELETE FROM intelligence_source_schedule WHERE source_id=?", (sid,))


def reserve(conn, source, scheduled, now):
    """Inside BEGIN IMMEDIATE, before start_source_run commits the claim."""
    sid = source["source_id"]
    row = conn.execute("SELECT due,retries FROM intelligence_source_schedule WHERE source_id=?",
                       (sid,)).fetchone()
    if scheduled and (not row or row[0] > now.timestamp()):
        return None
    if row:
        # Reserve the regular interval before HTTP, including after a crash.
        conn.execute("UPDATE intelligence_source_schedule SET due=?, retries=0 WHERE source_id=?",
                     (int(now.timestamp()) + source["interval_minutes"] * 60, sid))
    return row[1] if scheduled else 0


def retry(conn, sid, exc, attempt, now):
    # Never automatically replay timeouts or ambiguous transport failures.
    if not isinstance(exc, HTTPError) or exc.code not in (429, 503):
        return
    delay = BACKOFF[attempt] if attempt < len(BACKOFF) else 0
    value = (exc.headers or {}).get("Retry-After")
    if value:
        try:
            wait = int(value) if value.isascii() and value.isdigit() else (
                parsedate_to_datetime(value).timestamp() - now.timestamp())
            delay = max(delay, wait)
        except (TypeError, ValueError, OverflowError, OSError):
            return
    if delay > 0:
        due = min(253402300799, int(now.timestamp() + delay) + 1)
        if attempt < len(BACKOFF):
            conn.execute("UPDATE intelligence_source_schedule SET due=?, retries=? WHERE source_id=?",
                         (due, attempt + 1, sid))
        else:
            conn.execute("UPDATE intelligence_source_schedule SET due=max(due,?) WHERE source_id=?",
                         (due, sid))


def poll(connect, refresh, allowed, stop):
    while not stop.is_set():
        try:
            with connect() as conn:
                ids = [r[0] for r in conn.execute(
                    """SELECT s.source_id FROM intelligence_source_schedule s
                       JOIN intelligence_data_sources d USING(source_id)
                       WHERE d.enabled=1 AND s.due<=? ORDER BY s.due""",
                    (int(datetime.now(timezone.utc).timestamp()),))]
            for sid in ids:
                if stop.is_set() or not allowed():
                    break
                try:
                    refresh(sid, scheduled=True)
                except Exception as exc:
                    LOG.warning("Scheduled refresh failed (%s)", type(exc).__name__)
        except Exception as exc:
            LOG.warning("Source schedule scan failed (%s)", type(exc).__name__)
        stop.wait(15)
