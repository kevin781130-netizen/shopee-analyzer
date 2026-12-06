"""Safe multi-provider AI commentary for Shopee Intelligence.

Secrets are kept in the operating system credential store, never in SQLite or browser storage.
All provider requests are direct, bounded, non-streaming and reject redirects.
"""
from datetime import datetime, timezone
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
from urllib.parse import quote, urlsplit

MAX_RESPONSE = 256 * 1024
MAX_MODEL_LENGTH = 200
MAX_API_KEY_LENGTH = 4096
SERVICE_NAME = "Shopee Intelligence"
PROVIDERS = ("lm_studio", "openai", "claude", "gemini", "openai_compatible")
PROVIDER_LABELS = {
    "lm_studio": "LM Studio",
    "openai": "OpenAI",
    "claude": "Claude",
    "gemini": "Gemini",
    "openai_compatible": "OpenAI 相容 API",
}
OFFICIAL_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "claude": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}
DEFAULT_SETTINGS = {"provider": "lm_studio", "model": "", "endpoint": ""}
METRICS = ("rank", "score", "monthly_sales", "comparable_count",
           "margin_pct", "net_profit", "target_price")
SYSTEM_PROMPT = (
    "以繁體中文解讀規則式選品研究排名。只引用提供的數值與排名編號。"
    "不得創造市場數據、承諾銷量、修改分數或下達採購指令。"
    "說明樣本與成本估算限制。"
)
MODEL_RE = re.compile(r"[^\x00-\x1f\x7f]{1,200}\Z")
HOST_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


class AISettingsError(Exception):
    """Safe, user-displayable error code without provider response or secret content."""

    def __init__(self, code, status_code=422):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def init_ai_settings(conn):
    """Create the single-row provider configuration table; no secret columns exist."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS intelligence_ai_settings (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            endpoint TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )"""
    )


def _keyring_module():
    try:
        import keyring
        backend = keyring.get_keyring()
        if float(getattr(backend, "priority", 0)) <= 0:
            raise RuntimeError("no credential backend")
        return keyring
    except Exception as exc:
        raise AISettingsError("os_credential_store_unavailable", 503) from exc


def _secret_account(settings):
    provider = settings["provider"]
    if provider == "openai_compatible":
        fingerprint = hashlib.sha256(settings["endpoint"].encode("utf-8")).hexdigest()
        return "api_key:openai_compatible:" + fingerprint
    return "api_key:" + provider


def _read_secret(settings):
    keyring = _keyring_module()
    try:
        return keyring.get_password(SERVICE_NAME, _secret_account(settings)) or ""
    except Exception as exc:
        raise AISettingsError("os_credential_store_unavailable", 503) from exc


def _store_secret(settings, secret):
    keyring = _keyring_module()
    try:
        keyring.set_password(SERVICE_NAME, _secret_account(settings), secret)
    except Exception as exc:
        raise AISettingsError("os_credential_store_unavailable", 503) from exc


def _delete_secret(settings):
    keyring = _keyring_module()
    try:
        keyring.delete_password(SERVICE_NAME, _secret_account(settings))
    except Exception as exc:
        # A missing credential is already the requested end state.
        if type(exc).__name__ not in ("PasswordDeleteError", "PasswordError"):
            raise AISettingsError("os_credential_store_unavailable", 503) from exc


def get_api_key(settings):
    """Read the active provider secret from OS storage; never return it to an API route."""
    if settings["provider"] == "lm_studio":
        return os.environ.get("SHOPEE_LMSTUDIO_TOKEN", "")
    return _read_secret(settings)


def _validate_custom_endpoint(value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise AISettingsError("valid_https_endpoint_required")
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as exc:
        raise AISettingsError("invalid_endpoint") from exc
    host = parsed.hostname
    if (parsed.scheme not in ("https", "http") or not host
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or any(ord(ch) < 33 for ch in value)
            or "\\" in parsed.path or any(part == ".." for part in parsed.path.split("/"))):
        raise AISettingsError("invalid_endpoint")
    if port is not None and not 1 <= port <= 65535:
        raise AISettingsError("invalid_endpoint")
    try:
        address = ipaddress.ip_address(host)
        is_loopback = address.is_loopback
        if not is_loopback and not address.is_global:
            raise AISettingsError("endpoint_must_be_public_https")
    except ValueError:
        is_loopback = host.lower() == "localhost"
        try:
            ascii_host = host.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise AISettingsError("invalid_endpoint") from exc
        labels = ascii_host.split(".")
        if (not is_loopback and (len(labels) < 2 or len(ascii_host) > 253
                or any(not label or len(label) > 63 or not HOST_LABEL_RE.fullmatch(label)
                       for label in labels))):
            raise AISettingsError("invalid_endpoint")
        host = ascii_host
    if parsed.scheme == "http" and not is_loopback:
        raise AISettingsError("custom_remote_endpoint_requires_https")
    if parsed.scheme == "https" and not is_loopback:
        # HTTPS DNS results are checked and pinned again immediately before connecting.
        pass
    return value.strip().rstrip("/")


def _normalise_settings(payload):
    if not isinstance(payload, dict):
        raise AISettingsError("invalid_settings")
    allowed = {"provider", "model", "endpoint", "api_key", "clear_api_key"}
    if set(payload) - allowed:
        raise AISettingsError("unknown_settings_field")
    provider = payload.get("provider")
    if provider not in PROVIDERS:
        raise AISettingsError("unsupported_provider")
    model = payload.get("model")
    if not isinstance(model, str):
        raise AISettingsError("model_id_required")
    model = model.strip()
    if not MODEL_RE.fullmatch(model):
        raise AISettingsError("model_id_required")
    endpoint = ""
    if provider == "openai_compatible":
        endpoint = _validate_custom_endpoint(payload.get("endpoint", ""))
    api_key = payload.get("api_key", "")
    if not isinstance(api_key, str) or len(api_key) > MAX_API_KEY_LENGTH:
        raise AISettingsError("invalid_api_key")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in api_key):
        raise AISettingsError("invalid_api_key")
    api_key = api_key.strip()
    clear_api_key = payload.get("clear_api_key", False)
    if not isinstance(clear_api_key, bool) or (clear_api_key and api_key):
        raise AISettingsError("invalid_api_key_action")
    if provider == "lm_studio" and (api_key or clear_api_key):
        raise AISettingsError("lm_studio_does_not_use_saved_api_key")
    return {"provider": provider, "model": model, "endpoint": endpoint,
            "api_key": api_key, "clear_api_key": clear_api_key}


def save_ai_settings(conn, payload):
    """Persist non-secret settings in SQLite and credentials in the OS keychain."""
    settings = _normalise_settings(payload)
    if settings["provider"] != "lm_studio":
        if settings["api_key"]:
            _store_secret(settings, settings["api_key"])
        elif settings["clear_api_key"]:
            _delete_secret(settings)
    conn.execute(
        """INSERT INTO intelligence_ai_settings
           (singleton, provider, model, endpoint, updated_at)
           VALUES (1, ?, ?, ?, ?)
           ON CONFLICT(singleton) DO UPDATE SET
             provider=excluded.provider, model=excluded.model,
             endpoint=excluded.endpoint, updated_at=excluded.updated_at""",
        (settings["provider"], settings["model"], settings["endpoint"],
         datetime.now(timezone.utc).isoformat()),
    )
    return get_ai_settings(conn)


def get_ai_settings(conn):
    row = conn.execute(
        "SELECT provider, model, endpoint FROM intelligence_ai_settings WHERE singleton=1"
    ).fetchone()
    if row is None:
        settings = dict(DEFAULT_SETTINGS)
        settings["model"] = os.environ.get("SHOPEE_LMSTUDIO_MODEL", "").strip()
    else:
        settings = {"provider": row["provider"], "model": row["model"], "endpoint": row["endpoint"]}
    if settings["provider"] == "lm_studio":
        configured = bool(os.environ.get("SHOPEE_LMSTUDIO_TOKEN", ""))
        credential_store_available = True
    else:
        try:
            configured = bool(_read_secret(settings))
            credential_store_available = True
        except AISettingsError:
            configured = False
            credential_store_available = False
    return {
        **settings,
        "provider_label": PROVIDER_LABELS[settings["provider"]],
        "api_key_configured": configured,
        "api_key_required": settings["provider"] != "lm_studio",
        "credential_store_available": credential_store_available,
        "endpoint_editable": settings["provider"] == "openai_compatible",
    }


def _resolve_address(host, port, *, loopback=False):
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise AISettingsError("provider_host_unreachable", 502) from exc
    addresses = []
    for record in records:
        address = record[4][0]
        try:
            parsed = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError as exc:
            raise AISettingsError("provider_host_unreachable", 502) from exc
        if (loopback and not parsed.is_loopback) or (not loopback and not parsed.is_global):
            raise AISettingsError("endpoint_address_not_allowed", 422)
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise AISettingsError("provider_host_unreachable", 502)
    return addresses[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to a prevalidated public IP while retaining TLS hostname verification."""

    def __init__(self, host, port, address):
        super().__init__(host, port, timeout=30, context=ssl.create_default_context())
        self._connect_address = address

    def connect(self):
        sock = socket.create_connection((self._connect_address, self.port), self.timeout,
                                        self.source_address)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Connect to a prevalidated loopback IP without re-resolving the hostname."""

    def __init__(self, host, port, address):
        super().__init__(host, port, timeout=10)
        self._connect_address = address

    def connect(self):
        self.sock = socket.create_connection((self._connect_address, self.port), self.timeout,
                                             self.source_address)


def _post_json(url, payload, headers, *, allow_loopback_http=False):
    try:
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        host = parsed.hostname
        if (not host or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or any(ord(ch) < 33 for ch in url)):
            raise AISettingsError("invalid_endpoint")
        if parsed.scheme == "https":
            address = _resolve_address(host, port)
            connection = _PinnedHTTPSConnection(host, port, address)
        elif parsed.scheme == "http" and allow_loopback_http:
            address = _resolve_address(host, port, loopback=True)
            connection = _PinnedHTTPConnection(host, port, address)
        else:
            raise AISettingsError("https_required")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers = {"Content-Type": "application/json", "Accept": "application/json"}
        request_headers.update(headers)
        path = parsed.path or "/"
        connection.request("POST", path, body=body, headers=request_headers)
        response = connection.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise AISettingsError("provider_response_too_large", 502)
        if response.status < 200 or response.status >= 300:
            # Never surface provider response bodies: they may contain sensitive request details.
            raise AISettingsError("provider_http_error_" + str(response.status), 502)
        result = json.loads(raw.decode("utf-8"))
        if not isinstance(result, dict):
            raise AISettingsError("provider_invalid_response", 502)
        return result
    except AISettingsError:
        raise
    except (OSError, http.client.HTTPException, ssl.SSLError, ValueError, UnicodeError) as exc:
        raise AISettingsError("provider_unreachable_or_invalid_response", 502) from exc
    finally:
        if "connection" in locals():
            connection.close()


def _extract_openai(result):
    try:
        content = result["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        if isinstance(content, str) and content.strip():
            return content.strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        pass
    raise AISettingsError("provider_invalid_response", 502)


def _call_provider(settings, api_key, messages):
    provider = settings["provider"]
    model = settings["model"]
    if not model:
        raise AISettingsError("model_not_configured")
    if provider != "lm_studio" and not api_key:
        raise AISettingsError("api_key_not_configured", 422)

    if provider in ("lm_studio", "openai", "openai_compatible"):
        if provider == "lm_studio":
            base = "http://127.0.0.1:1234/v1"
            allow_loopback = True
        elif provider == "openai":
            base = OFFICIAL_ENDPOINTS["openai"]
            allow_loopback = False
        else:
            base = settings["endpoint"]
            allow_loopback = True
        payload = {"model": model, "stream": False, "messages": messages}
        if provider == "openai":
            payload["max_completion_tokens"] = 600
        else:
            payload["max_tokens"] = 600
        headers = {"Authorization": "Bearer " + api_key} if api_key else {}
        result = _post_json(base.rstrip("/") + "/chat/completions", payload, headers,
                            allow_loopback_http=allow_loopback)
        return _extract_openai(result)

    if provider == "claude":
        system = "\n".join(item["content"] for item in messages if item["role"] == "system")
        user_messages = [item for item in messages if item["role"] != "system"]
        payload = {"model": model, "max_tokens": 600, "system": system,
                   "messages": user_messages}
        result = _post_json(OFFICIAL_ENDPOINTS["claude"] + "/messages", payload, {
            "x-api-key": api_key, "anthropic-version": "2023-06-01",
        })
        try:
            text = "".join(item.get("text", "") for item in result["content"]
                           if item.get("type") == "text")
            if text.strip():
                return text.strip()
        except (KeyError, TypeError, AttributeError):
            pass
        raise AISettingsError("provider_invalid_response", 502)

    if provider == "gemini":
        contents = []
        system = ""
        for item in messages:
            if item["role"] == "system":
                system = item["content"]
            else:
                contents.append({"role": "user" if item["role"] == "user" else "model",
                                 "parts": [{"text": item["content"]}]})
        payload = {"contents": contents, "generationConfig": {"maxOutputTokens": 600}}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        url = (OFFICIAL_ENDPOINTS["gemini"] + "/models/" + quote(model, safe="")
               + ":generateContent")
        result = _post_json(url, payload, {"x-goog-api-key": api_key})
        try:
            text = "".join(part.get("text", "") for part in
                           result["candidates"][0]["content"]["parts"])
            if text.strip():
                return text.strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            pass
        raise AISettingsError("provider_invalid_response", 502)

    raise AISettingsError("unsupported_provider")


def test_provider_connection(settings):
    """Send a minimal prompt only after the operator explicitly requests a test."""
    try:
        api_key = get_api_key(settings)
        content = _call_provider(settings, api_key, [
            {"role": "system", "content": "You are a connection test. Do not use tools."},
            {"role": "user", "content": "Reply with exactly: OK"},
        ])
        return {"status": "available", "provider": settings["provider"],
                "model": settings["model"], "response": content[:200]}
    except AISettingsError as exc:
        return {"status": "unavailable", "provider": settings["provider"],
                "model": settings["model"], "reason": exc.code}


def explain_rank(ranked, settings):
    """Send only numeric ranking metrics; AI text cannot mutate or reorder the ranking."""
    if not settings.get("model"):
        return {"status": "unavailable", "reason": "model_not_configured"}
    if not ranked.get("data"):
        return {"status": "unavailable", "reason": "no_eligible_candidates"}
    rows = [{key: item[key] for key in METRICS} for item in ranked["data"][:10]]
    try:
        api_key = get_api_key(settings)
        content = _call_provider(settings, api_key, [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(rows, ensure_ascii=False)},
        ])
        return {"status": "available", "source": settings["provider"],
                "model": settings["model"], "text": content[:8000], "verified": False}
    except AISettingsError as exc:
        return {"status": "unavailable", "reason": exc.code}
