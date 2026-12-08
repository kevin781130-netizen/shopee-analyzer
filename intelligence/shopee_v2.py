"""Opt-in Shopee v2 shop integration. Only fixed production API paths are used."""
from decimal import Decimal
import hashlib
import hmac
import json
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, ProxyHandler, build_opener

from .authorized_feed import MAX_BYTES, MAX_ROWS, NoRedirect
from .provider_registry import ProviderRegistryError as Error

HOST = "https://partner.shopeemobile.com"


def positive(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise Error("shopee_invalid_id")
    return value


def number(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdigit() or len(value) > 19:
        raise Error("shopee_invalid_id")
    return positive(int(value))


def signed(c, path, shop=True):
    stamp = int(time.time())
    pid = number(c["partner_id"])
    args = dict(partner_id=pid, timestamp=stamp)
    base = f"{pid}{path}{stamp}"
    if shop:
        sid = number(c["shop_id"])
        args.update(shop_id=sid, access_token=c["access_token"])
        base += c["access_token"] + str(sid)
    args["sign"] = hmac.new(c["partner_key"].encode(), base.encode(), "sha256").hexdigest()
    return HOST + path + "?" + urlencode(args)


def authorization_url(partner_id, key, redirect):
    target = urlsplit(redirect)
    if target.scheme != "https" or not target.hostname or target.username or target.fragment or not key:
        raise Error("shopee_invalid_redirect_or_key")
    return signed(dict(partner_id=partner_id, partner_key=key),
                  "/api/v2/shop/auth_partner", False) + "&" + urlencode({"redirect": redirect})


def call(c, route, *, body=None, **params):
    url = signed(c, "/api/v2/" + route, body is None)
    if params:
        url += "&" + urlencode(params)
    req = Request(url, data=json.dumps(body).encode() if body else None,
                  headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=20) as response:
            raw = response.read(MAX_BYTES + 1)
            if response.status != 200 or len(raw) > MAX_BYTES:
                raise Error("shopee_invalid_response", 502)
        data = json.loads(raw, parse_float=Decimal)
    except HTTPError as exc:
        if body is None and exc.code in (429, 503):
            raise HTTPError(HOST, exc.code, "busy", exc.headers, None) from None
        raise Error("shopee_http_error", 502) from None
    except (OSError, ValueError):
        raise Error("shopee_transport_error", 502) from None
    if not isinstance(data, dict) or data.get("error"):
        code = data.get("error") if isinstance(data, dict) else None
        if code in ("error_auth", "invalid_access_token", "error_access_token"):
            raise Error("shopee_reauthorize", 401)
        raise Error("shopee_api_rejected", 502)
    return data


def tokens(c, initial=False):
    body = dict(partner_id=number(c["partner_id"]), shop_id=number(c["shop_id"]))
    field = "code" if initial else "refresh_token"
    body[field] = c[field]
    route = "auth/token/get" if initial else "auth/access_token/get"
    data = call(c, route, body=body)
    ttl = data.get("expire_in")
    if (type(ttl) is not int or ttl <= 60 or
            data.get("shop_id", body["shop_id"]) != body["shop_id"] or
            any(not isinstance(data.get(k), str) or not data[k].strip() or len(data[k]) > 4096
                for k in ("access_token", "refresh_token"))):
        raise Error("shopee_invalid_token_response", 502)
    return {**{k: v for k, v in c.items() if k != "code"},
            "access_token": data["access_token"], "refresh_token": data["refresh_token"],
            "expires_at": str(int(time.time()) + ttl)}


def pages(c, orders=False, *, check=lambda: None):
    cursor, seen = ("" if orders else 0), set()
    end = int(time.time())
    for _ in range(100):
        if cursor in seen:
            break
        seen.add(cursor)
        check()
        if orders:
            data = call(c, "order/get_order_list", time_range_field="create_time",
                        time_from=end-604800, time_to=end, page_size=100,
                        order_status="COMPLETED", cursor=cursor)
            key, more, nxt = "order_list", "more", "next_cursor"
        else:
            data = call(c, "product/get_item_list", offset=cursor, page_size=50,
                        item_status="NORMAL")
            key, more, nxt = "item", "has_next_page", "next_offset"
        page = data.get("response", {})
        if (not isinstance(page, dict) or type(page.get(more)) is not bool
                or not isinstance(page.get(key), list)
                or len(page[key]) > (100 if orders else 50)):
            raise Error("shopee_invalid_page", 502)
        yield page[key]
        if not page[more]:
            return
        cursor = page.get(nxt)
        if (orders and (not isinstance(cursor, str) or not cursor)) or (
                not orders and (type(cursor) is not int or cursor <= 0)):
            break
    raise Error("shopee_incomplete_pagination", 502)


def collect(c, now, *, check=lambda: None):
    shop = number(c["shop_id"])
    check()
    info = call(c, "shop/get_shop_info")
    if info.get("region") != "TW" or info.get("shop_id", shop) != shop:
        raise Error("shopee_wrong_shop_or_region")
    rows, seen = [], set()
    for page in pages(c, check=check):
        ids = [positive(i["item_id"]) for i in page]
        if not ids:
            continue
        if len(set(ids)) != len(ids) or seen.intersection(ids):
            raise Error("shopee_duplicate_item")
        seen.update(ids)
        check()
        data = call(c, "product/get_item_base_info", item_id_list=",".join(map(str, ids)))
        items = data["response"]["item_list"]
        if sorted(positive(i["item_id"]) for i in items) != sorted(ids):
            raise Error("shopee_incomplete_items")
        for item in items:
            pid = item["item_id"]
            if item.get("item_status") != "NORMAL" or type(item.get("has_model")) is not bool:
                raise Error("shopee_invalid_item")
            variants = [item]
            evidence = data
            if item["has_model"]:
                check()
                evidence = call(c, "product/get_model_list", item_id=pid)
                variants = evidence["response"]["model"]
                if not variants:
                    raise Error("shopee_missing_models")
            models = set()
            for variant in variants:
                mid = positive(variant["model_id"]) if item["has_model"] else 0
                prices = variant["price_info"]
                if mid in models or len(prices) != 1 or prices[0]["currency"] != "TWD":
                    raise Error("shopee_ambiguous_price")
                models.add(mid)
                identity = f"shopee:tw:{shop}:{pid}:{mid}"
                request_id = evidence.get("request_id")
                if not isinstance(request_id, str) or not request_id.strip():
                    raise Error("shopee_missing_receipt")
                digest = hashlib.sha256((request_id + ":" + identity).encode()).hexdigest()
                rows.append(dict(product_id=identity, name=item["item_name"],
                                 price=str(prices[0]["current_price"]), market="tw", currency="TWD",
                                 source_url=f"https://shopee.tw/product/{shop}/{pid}",
                                 observed_at=now.isoformat(), evidence_id="shopee-v2:" + digest,
                                 sales_period="unknown", sales=None))
                if len(rows) > MAX_ROWS:
                    raise Error("shopee_batch_too_large")
    if not rows:
        raise Error("shopee_no_products")
    stats = {}
    if c.get("orders") == "yes":
        numbers = set()
        for page in pages(c, True, check=check):
            for order in page:
                sn = order.get("order_sn")
                if not isinstance(sn, str) or not sn.strip():
                    raise Error("shopee_invalid_order")
                numbers.add(sn)
        stats["completed_orders_created_7d"] = len(numbers)
    return {"schema_version": 1, "rows": rows}, stats


if __name__ == "__main__":
    from getpass import getpass
    print(authorization_url(input("Partner ID: ").strip(), getpass("Partner Key: ").strip(),
                            input("Registered HTTPS redirect: ").strip()))
