"""Nexscope Taiwan search qualification adapter, explicitly invoked, never writes DB."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import urllib.request

from .authorized_feed import NoRedirect, MAX_BYTES
from .data_gate import assess_snapshot

ENDPOINT = "https://api.nexscope.ai/yy/shopee/getProductInfos"
MAX_PAGE = 20
WINDOW = timedelta(hours=24)
ID_RE = re.compile(r"[0-9]{1,30}\Z")
STATIONS = ("TW", "taiwan")


def build_query(keyword, station, page_size=20):
    if station not in STATIONS:
        raise ValueError("confirm Taiwan station code with provider")
    if not isinstance(keyword, str) or not 1 <= len(keyword.strip()) <= 100:
        raise ValueError("keyword required (1–100 characters)")
    if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE:
        raise ValueError("page size must be 1–20")
    return {"station": station, "keyword": keyword.strip(), "keywordType": 1,
            "page": 1, "pageSize": page_size, "orderBy": "sold", "orderByType": "DESC"}


def _json(raw):
    def invalid_constant(_value):
        raise ValueError("nonfinite JSON number")
    if len(raw) > MAX_BYTES:
        raise ValueError("response too large")
    return json.loads(raw, parse_float=Decimal, parse_constant=invalid_constant)


def fetch_search(query, *, key, attested=False, allow_charge=False):
    if attested is not True or allow_charge is not True:
        raise ValueError("explicit data permission and one-call credit approval required")
    if not isinstance(key, str) or not key.strip() or any(ord(c) < 33 for c in key):
        raise ValueError("NEXSCOPE_API_KEY required")
    if query != build_query(query["keyword"], query["station"], query["pageSize"]):
        raise ValueError("invalid bounded query")
    req = urllib.request.Request(ENDPOINT, method="POST",
                                 headers={"Authorization": "Bearer " + key,
                                          "Content-Type": "application/json",
                                          "Accept": "application/json"},
                                 data=json.dumps(query).encode())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=20) as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("unexpected API response")
        return _json(response.read(MAX_BYTES + 1))


def _stamp(value, now):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.utcoffset() is None or not timedelta(0) <= now - dt <= WINDOW:
            return None
        return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, TypeError, OverflowError):
        return None


def _decimal(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        return None
    try:
        d = Decimal(value)
        if not d.is_finite() or not 0 < d <= Decimal("9999999999.999999") or d.as_tuple().exponent < -6:
            return None
        return d
    except ArithmeticError:
        return None


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**63-1 else None


def _id(value):
    return value if isinstance(value, str) and ID_RE.fullmatch(value) else None


def _url(row, shop, pid):
    for value in (row.get("shopeeUrl"), row.get("productUrl")):
        if not isinstance(value, str):
            continue
        try:
            u = urlsplit(value)
            if u.scheme != "https" or u.netloc not in ("shopee.tw", "www.shopee.tw"):
                continue
            path = u.path.rstrip("/")
            if path == f"/product/{shop}/{pid}" or re.search(r"-i\." + shop + r"\." + pid + r"$", path):
                return f"https://{u.netloc}{u.path}"
        except ValueError:
            continue
    return None


def qualify_response(body, *, now, page_size=20):
    """Return review-only candidates, never a verified market feed or DB mutation."""
    if now.utcoffset() is None or type(page_size) is not int or not 1 <= page_size <= MAX_PAGE:
        raise ValueError("invalid clock or page size")
    if not isinstance(body, dict) or type(body.get("code")) is not int or body["code"] != 0:
        raise ValueError("provider business failure or unknown response envelope")
    data = body.get("data")
    if not isinstance(data, dict) or data.get("sourceType") != "shopee":
        raise ValueError("unexpected provider data source")
    products = data.get("products")
    if not isinstance(products, list) or len(products) > page_size:
        raise ValueError("missing or oversized product list")
    reviewed, excluded = [], []
    seen = set()
    for index, row in enumerate(products):
        if not isinstance(row, dict):
            excluded.append({"index": index, "reasons": ["invalid_row"]})
            continue
        shop, pid = _id(row.get("shopId")), _id(row.get("pid"))
        identity = f"{shop}-{pid}" if shop and pid else None
        name = row.get("title")
        price, low, high = (_decimal(row.get(k)) for k in ("price","minPrice","maxPrice"))
        observed = _stamp(row.get("lastModiTime"), now)
        sales_time = _stamp(row.get("statTime"), now)
        actual_sales, estimate, historical = (_count(row.get(k)) for k in ("sold","estimateSold","historicalSold"))
        reasons = []
        if not identity or not isinstance(name, str) or not 0 < len(name.strip()) <= 500:
            reasons.append("missing_identity_or_title")
        if row.get("currency") != "TWD":
            reasons.append("currency_not_confirmed")
        url = _url(row, shop, pid) if identity else None
        if url is None:
            reasons.append("taiwan_listing_url_not_confirmed")
        if price is None or low != price or high != price or type(row.get("skuNumber")) is not int or row["skuNumber"] != 1:
            reasons.append("single_sku_price_not_confirmed")
        if type(row.get("status")) is not int or row["status"] != 1 or type(row.get("notExist")) is not int or row["notExist"] != 0:
            reasons.append("active_listing_not_confirmed")
        if observed is None:
            reasons.append("price_time_missing_ambiguous_or_stale")
        if identity in seen:
            reasons.append("duplicate_listing")
        if identity:
            seen.add(identity)
        if reasons:
            excluded.append({"index": index, "product_id": identity, "reasons": reasons})
            continue
        # Keep statistics time distinct. Only pair the documented 30-day count
        # with the observed price if the two timestamps refer to the same instant.
        use_sales = actual_sales is not None and sales_time == observed
        candidate = {"product_id": identity, "name": name.strip(), "price": format(price,"f"),
                     "source_url": url, "observed_at": observed, "market": "tw", "currency": "TWD",
                     "sales_period": "30d" if use_sales else "unknown",
                     "sales": actual_sales if use_sales else None}
        # Content fingerprint is not provider authentication or a proof of accuracy.
        fingerprint = hashlib.sha256(json.dumps(candidate, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        candidate["evidence_id"] = "nexscope-review:" + fingerprint
        gate = assess_snapshot(dict(candidate, observed_at=datetime.fromisoformat(observed),
                                    source_kind="licensed_provider", source_authorized=True,
                                    evidence_verified=True, is_demo=False), now=now)
        if not gate.price_eligible:
            excluded.append({"index": index,"product_id": identity,"reasons":list(gate.reasons)})
            continue
        reviewed.append({"index": index, "candidate": candidate,
                         "provider_stats_time": row.get("statTime") if isinstance(row.get("statTime"),str) else None,
                         "provider_price_time": row.get("lastModiTime"),
                         "provider_sold_30d": actual_sales, "provider_estimated_30d": estimate,
                         "provider_lifetime_sold": historical,
                         "sales_eligible": use_sales, "requires_operator_review": True})
    # A repeated identity invalidates *every* occurrence, including an earlier valid one.
    duplicates = {x["product_id"] for x in excluded if "duplicate_listing" in x["reasons"]}
    if duplicates:
        for item in reviewed[:]:
            if item["candidate"]["product_id"] in duplicates:
                reviewed.remove(item)
                excluded.append({"index": item["index"],"product_id":item["candidate"]["product_id"],
                                 "reasons":["duplicate_listing"]})
    return {"status":"review_required", "source":"nexscope", "market":"tw",
            "received":len(products), "qualified":len(reviewed), "excluded":len(excluded),
            "provider_total":_count(data.get("totalSize")), "reported_credits":_count(data.get("costToken")),
            "candidates":reviewed, "rejections":excluded, "database_written":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyword", required=True)
    parser.add_argument("--station", choices=STATIONS, required=True,
                        help="Taiwan station identifier confirmed with provider")
    parser.add_argument("--page-size", type=int, default=20)
    parser.add_argument("--input", type=Path, help="Existing authorized response JSON (no API call)")
    parser.add_argument("--output", type=Path, required=True, help="New local review report, not a feed")
    parser.add_argument("--authorization-reference", required=True, help="Nonsecret permission reference")
    parser.add_argument("--attest-authorized", action="store_true")
    parser.add_argument("--allow-one-call", action="store_true", help="Explicitly approve one potentially charged request")
    args = parser.parse_args()
    if not args.attest_authorized or not 0 < len(args.authorization_reference.strip()) <= 500:
        parser.error("confirm market-research and local retention rights")
    if args.output.exists():
        parser.error("output already exists")
    try:
        query = build_query(args.keyword, args.station, args.page_size)
        if args.input:
            with args.input.open("rb") as fh:
                body = _json(fh.read(MAX_BYTES + 1))
        else:
            body = fetch_search(query, key=os.environ.get("NEXSCOPE_API_KEY",""),
                                attested=True, allow_charge=args.allow_one_call)
        report = qualify_response(body, now=datetime.now(timezone.utc), page_size=args.page_size)
        report.update(query=query, authorization_reference=args.authorization_reference.strip(),
                      acquisition="local_sample" if args.input else "one_api_call")
        with args.output.open("x",encoding="utf-8") as fh:
            json.dump(report,fh,ensure_ascii=False,indent=2)
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, RecursionError) as exc:
        parser.exit(1, "Qualification failed: " + type(exc).__name__ + "\n")
    print(f"Received {report['received']}; qualified for review {report['qualified']}; excluded {report['excluded']}. No DB writes.")


if __name__ == "__main__":
    main()
