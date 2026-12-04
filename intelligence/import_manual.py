"""Local operator-reviewed JSON import. No collection or network requests."""
import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .snapshot_store import init_snapshot_table, record_verified_snapshot

FIELDS = {"product_id", "name", "price", "source_url", "evidence_id",
          "observed_at", "sales_period", "sales"}


def import_manual(conn, rows, *, now, attested):
    if attested is not True:
        raise ValueError("operator review required")
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected nonempty JSON array")
    with conn:
        init_snapshot_table(conn)
        for row in rows:
            if not isinstance(row, dict) or set(row) != FIELDS:
                raise ValueError("unexpected or missing fields")
            record = dict(row, observed_at=datetime.fromisoformat(row["observed_at"]),
                          market="tw", currency="TWD", source_kind="manual",
                          source_authorized=True, evidence_verified=True, is_demo=False)
            record_verified_snapshot(conn, record, now=now)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--attest-reviewed", action="store_true",
                        help="I have checked each observation, its evidence and permission to use it")
    args = parser.parse_args()
    if not args.attest_reviewed:
        parser.error("--attest-reviewed is required; this is an operator attestation")
    conn = sqlite3.connect(args.db)
    try:
        count = import_manual(conn, json.loads(args.input.read_text(encoding="utf-8")),
                              now=datetime.now(timezone.utc), attested=True)
    except (ValueError, TypeError, sqlite3.Error, OSError) as exc:
        parser.exit(1, f"Import rejected: {exc}\n")
    finally:
        conn.close()
    print(f"Imported {count} operator-reviewed observations")


if __name__ == "__main__":
    main()
