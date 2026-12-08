"""One explicitly authorized HTTPS normalized feed refresh, via local CLI only."""
import argparse
from datetime import datetime, timezone
import ipaddress
import json
import os
import re
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
import urllib.request

from contextlib import nullcontext
from .snapshot_store import init_snapshot_table, normalize_verified_snapshot

MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 5000
KINDS = ("authorized_api", "licensed_provider")
ROW_FIELDS = {"product_id", "name", "price", "source_url", "evidence_id",
              "observed_at", "market", "currency", "sales_period", "sales"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


HOST_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def _normalize_feed_hostname(host):
    if not isinstance(host, str) or not host or "*" in host:
        raise ValueError("invalid feed hostname")
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("invalid feed hostname") from exc
    try:
        ipaddress.ip_address(ascii_host)
    except ValueError:
        pass
    else:
        raise ValueError("feed allowlist must use DNS hostnames, not IP addresses")
    labels = ascii_host.split(".")
    if (len(ascii_host) > 253 or len(labels) < 2
            or any(not label or len(label) > 63 or not HOST_LABEL_RE.fullmatch(label)
                   for label in labels)):
        raise ValueError("invalid feed hostname")
    return ascii_host


def _configured_feed_hosts(allowed_hosts=None):
    if allowed_hosts is None:
        configured = os.environ.get("SHOPEE_FEED_ALLOWED_HOSTS", "")
        hosts = configured.split(",") if configured.strip() else []
    elif isinstance(allowed_hosts, str):
        hosts = allowed_hosts.split(",")
    else:
        hosts = list(allowed_hosts)
    if not hosts:
        raise ValueError("SHOPEE_FEED_ALLOWED_HOSTS allowlist required")
    return {_normalize_feed_hostname(host.strip()) if isinstance(host, str)
            else _normalize_feed_hostname(host) for host in hosts}


def validate_endpoint(endpoint, *, allowed_hosts=None):
    if not isinstance(endpoint, str):
        raise ValueError("HTTPS endpoint required")
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError as exc:
        raise ValueError("invalid HTTPS endpoint") from exc
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.password is not None or url.fragment or url.query
            or port not in (None, 443) or any(ord(c) < 33 for c in endpoint)):
        raise ValueError("HTTPS endpoint required without credentials, query, fragment or custom port")
    host = _normalize_feed_hostname(url.hostname)
    if host not in _configured_feed_hosts(allowed_hosts):
        raise ValueError("feed host is not allowlisted")
    return endpoint


def fetch_feed(endpoint, *, token="", allowed_hosts=None):
    endpoint = validate_endpoint(endpoint, allowed_hosts=allowed_hosts)
    headers = {"Accept": "application/json", "User-Agent": "ShopeeIntelligence/1"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(endpoint, headers=headers, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=20) as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("expected successful JSON feed")
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("feed too large")
    return json.loads(raw)


def import_feed(conn, body, *, now, source_kind, authorization_reference, attested, caller_transaction=False):
    """Trust the explicitly approved source contract, not flags in remote JSON."""
    if attested is not True or source_kind not in KINDS:
        raise ValueError("explicit source approval required")
    if (not isinstance(authorization_reference, str)
            or not authorization_reference.strip() or len(authorization_reference) > 500):
        raise ValueError("authorization reference required")
    if not isinstance(body, dict) or set(body) != {"schema_version", "rows"} or type(body["schema_version"]) is not int or body["schema_version"] != 1:
        raise ValueError("unsupported feed envelope")
    rows = body["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError("expected 1–5000 observations")
    inserted = unchanged = 0
    if caller_transaction and not conn.in_transaction:
        raise ValueError("active_transaction_required")
    with nullcontext() if caller_transaction else conn:
        init_snapshot_table(conn)
        # Acquire the write lock before duplicate checks, including all-duplicate batches.
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        for row in rows:
            if not isinstance(row, dict) or set(row) != ROW_FIELDS:
                raise ValueError("invalid observation fields")
            if not isinstance(row["product_id"], str) or not 0 < len(row["product_id"].strip()) <= 200:
                raise ValueError("invalid product identifier")
            stamp = datetime.fromisoformat(row["observed_at"])
            record = dict(row, observed_at=stamp, source_kind=source_kind,
                          source_authorized=True, evidence_verified=True, is_demo=False,
                          authorization_reference=authorization_reference)
            payload = normalize_verified_snapshot(record, now=now)
            existing = conn.execute(
                "SELECT payload FROM intelligence_snapshots WHERE product_id=? AND observed_at=?",
                (payload["product_id"], payload["observed_at"])).fetchone()
            if existing:
                if json.loads(existing[0]) != payload:
                    raise ValueError("conflicting duplicate observation")
                unchanged += 1
            else:
                conn.execute("INSERT INTO intelligence_snapshots(product_id,observed_at,payload) VALUES (?,?,?)",
                             (payload["product_id"], payload["observed_at"], json.dumps(payload,ensure_ascii=False)))
                inserted += 1
    return {"inserted": inserted, "unchanged": unchanged}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--endpoint", help="Approved normalized HTTPS feed URL")
    source.add_argument("--input", type=Path, help="Approved normalized JSON export")
    parser.add_argument("--source-kind", choices=KINDS, required=True)
    parser.add_argument("--authorization-reference", required=True,
                        help="Nonsecret reference to market-research data-use permission")
    parser.add_argument("--attest-authorized", action="store_true")
    args = parser.parse_args()
    if not args.attest_authorized or not args.authorization_reference.strip():
        parser.error("confirm source permission and data contract before importing")
    try:
        if args.input:
            with args.input.open("rb") as fh:
                raw = fh.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("feed too large")
            body = json.loads(raw)
        else:
            body = fetch_feed(args.endpoint, token=os.environ.get("SHOPEE_FEED_TOKEN", ""))
        conn = sqlite3.connect(args.db)
        try:
            result = import_feed(conn, body, now=datetime.now(timezone.utc),
                                 source_kind=args.source_kind,
                                 authorization_reference=args.authorization_reference,
                                 attested=True)
        finally:
            conn.close()
    except (OSError, ValueError, TypeError, ArithmeticError, sqlite3.Error, RecursionError) as exc:
        # Do not print remote response bodies, authorization headers or credential values.
        parser.exit(1, "Feed refresh failed: " + type(exc).__name__ + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
