"""Optional local UI ingress; independent of the legacy public API."""
import hmac
import ipaddress
import json
import os
import re

from fastapi import HTTPException

MAX_BODY = 1024 * 1024
TOKEN_RE = re.compile(r"[a-f0-9]{64}\Z")
HOST_RE = re.compile(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?\Z", re.IGNORECASE)


def is_local_host_header(host):
    """Accept only explicit loopback hostnames; reject DNS-rebinding host headers."""
    return isinstance(host, str) and bool(HOST_RE.fullmatch(host))


def is_loopback_client(request):
    """Require the actual TCP peer to be loopback, independent of Host headers."""
    try:
        return (request.client is not None
                and ipaddress.ip_address(request.client.host).is_loopback)
    except (AttributeError, TypeError, ValueError):
        return False


def _local(request):
    return (is_loopback_client(request)
            and is_local_host_header(request.headers.get("host", "")))


def operator_page_token(request):
    token = os.environ.get("SHOPEE_OPERATOR_TOKEN", "")
    return token if _local(request) and TOKEN_RE.fullmatch(token) else ""


def require_local_operator(request, *, require_json=True, require_origin=True):
    """Authenticate loopback operator actions; safe reads may omit Origin."""
    token = operator_page_token(request)
    if not token:
        raise HTTPException(403, "local operator import disabled")
    host = request.headers.get("host", "")
    supplied = request.headers.get("x-operator-token", "")
    origin = request.headers.get("origin")
    expected_origin = "http://" + host
    if ((require_origin and origin != expected_origin)
            or (origin is not None and origin != expected_origin)
            or not TOKEN_RE.fullmatch(supplied)
            or not hmac.compare_digest(token, supplied)):
        raise HTTPException(403, "local operator authorization required")
    if (require_json
            and request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"):
        raise HTTPException(415, "application/json required")


async def read_import_payload(request):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "import exceeds 1 MiB")
        data.extend(chunk)
    try:
        body = json.loads(data)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise HTTPException(422, "invalid JSON") from exc
    if (not isinstance(body, dict) or set(body) != {"attested", "rows"}
            or body["attested"] is not True or not isinstance(body["rows"], list)
            or not 1 <= len(body["rows"]) <= 1000):
        raise HTTPException(422, "explicit review and 1–1000 rows required")
    return body["rows"]
