"""Operator-attested cost and competition profiles, local CLI only."""
import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .selection import import_profiles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--attest-reviewed", action="store_true")
    args = parser.parse_args()
    if not args.attest_reviewed:
        parser.error("operator must review and attest to all evidence and comparable cohort definitions")
    conn = sqlite3.connect(args.db)
    try:
        count = import_profiles(conn, json.loads(args.input.read_text(encoding="utf-8")),
                                now=datetime.now(timezone.utc), attested=True)
    except (ValueError, TypeError, KeyError, ArithmeticError, sqlite3.Error, OSError) as exc:
        parser.exit(1, f"Profile import rejected: {exc}\n")
    finally:
        conn.close()
    print(f"Imported {count} reviewed candidate profiles")


if __name__ == "__main__":
    main()
