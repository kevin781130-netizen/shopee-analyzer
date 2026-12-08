"""Registry and secure configuration boundary for multiple market-data APIs.

Shopee v2 requires explicit operator opt-in. Secrets stay in the OS vault.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import os
import ipaddress
import json
import re
import sqlite3
from urllib.parse import urlsplit
import uuid


SERVICE_NAME = "Shopee Intelligence Data Sources"
MIN_INTERVAL_MINUTES = 15
MAX_INTERVAL_MINUTES = 10080
MAX_CREDENTIAL_LENGTH = 4096
MAX_CREDENTIAL_BLOB_LENGTH = 16384
MAX_NAME_LENGTH = 120
MAX_AUTHORIZATION_REFERENCE_LENGTH = 500
KEY_RE = re.compile(r"[a-z][a-z0-9_]{1,63}\Z")
HOST_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
SUPPORTED_SOURCE_KINDS = ("authorized_api", "licensed_provider")


class ProviderRegistryError(Exception):
    """Stable, non-secret error suitable for mapping to an HTTP response."""

    def __init__(self, code, status_code=422):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class ProviderSpec:
    key: str
    label: str
    adapter_key: str
    ready: bool
    source_kind: str
    markets: tuple
    credential_fields: tuple
    description: str


class ProviderRegistry:
    """Explicit allowlist of provider types; never imports code from user input."""

    def __init__(self, providers=()):
        self._providers = {}
        for provider in providers:
            self.register(provider)

    def register(self, provider):
        if not isinstance(provider, ProviderSpec):
            raise ProviderRegistryError("invalid_provider_definition")
        if not isinstance(provider.key, str) or not KEY_RE.fullmatch(provider.key):
            raise ProviderRegistryError("invalid_provider_key")
        if provider.key in self._providers:
            raise ProviderRegistryError("duplicate_provider_key")
        if (not isinstance(provider.label, str) or not provider.label.strip()
                or not isinstance(provider.description, str)
                or not isinstance(provider.ready, bool)):
            raise ProviderRegistryError("invalid_provider_definition")
        if not isinstance(provider.markets, tuple) or not provider.markets:
            raise ProviderRegistryError("invalid_provider_markets")
        if any(not isinstance(market, str) or not KEY_RE.fullmatch(market)
               for market in provider.markets):
            raise ProviderRegistryError("invalid_provider_markets")
        if not isinstance(provider.credential_fields, tuple):
            raise ProviderRegistryError("invalid_provider_credentials")
        if any(not isinstance(field, str) or not KEY_RE.fullmatch(field)
               for field in provider.credential_fields):
            raise ProviderRegistryError("invalid_provider_credentials")
        if provider.ready:
            if (not isinstance(provider.adapter_key, str) or not provider.adapter_key
                    or provider.source_kind not in SUPPORTED_SOURCE_KINDS):
                raise ProviderRegistryError("ready_provider_requires_adapter_and_source_kind")
        elif provider.adapter_key or provider.source_kind:
            raise ProviderRegistryError("pending_provider_cannot_claim_adapter")
        self._providers[provider.key] = provider
        return provider

    def get(self, provider_key):
        provider = self._providers.get(provider_key)
        if provider is None:
            raise ProviderRegistryError("unknown_provider")
        return provider

    def list(self):
        return [
            {
                "key": item.key,
                "label": item.label,
                "adapter_key": item.adapter_key or None,
                "ready": item.ready,
                "source_kind": item.source_kind or None,
                "markets": list(item.markets),
                "credential_fields": list(item.credential_fields),
                "description": item.description,
            }
            for item in self._providers.values()
        ]


SHOPEE_ENABLED = os.environ.get("SHOPEE_OPEN_PLATFORM_V2") == "1"

DEFAULT_REGISTRY = ProviderRegistry((
    ProviderSpec(
        key="authorized_json_feed",
        label="Authorized JSON Feed",
        adapter_key="normalized_json_v1",
        ready=True,
        source_kind="authorized_api",
        markets=("tw",),
        credential_fields=("bearer_token",),
        description="使用者有權存取、且符合 Shopee Intelligence normalized JSON v1 契約的 API。",
    ),
    ProviderSpec(
        key="licensed_json_feed",
        label="Licensed Market Data Feed",
        adapter_key="normalized_json_v1",
        ready=True,
        source_kind="licensed_provider",
        markets=("tw",),
        credential_fields=("bearer_token",),
        description="具有明確資料授權、且符合 normalized JSON v1 契約的第三方市場資料 Feed。",
    ),
    ProviderSpec(
        key="shopee_open_platform",
        label="Shopee Open Platform",
        adapter_key="shopee_v2" if SHOPEE_ENABLED else "",
        ready=SHOPEE_ENABLED,
        source_kind="authorized_api" if SHOPEE_ENABLED else "",
        markets=("tw",),
        credential_fields=("partner_id", "partner_key", "shop_id", "code", "orders"),
        description="台灣授權店鋪。使用本機授權工具取得 code，訂單查詢預設關閉。尚未實店驗證。",
    ),
    ProviderSpec(
        key="nexscope", label="Nexscope TW", adapter_key="nexscope",
        ready=True, source_kind="licensed_provider", markets=("tw",),
        credential_fields=("api_key", "keyword"),
        description="台灣商品關鍵字查詢，每次最多 20 筆。可能扣點，須逐筆審核。",
    ),
    ProviderSpec(
        key="third_party_market_api",
        label="Third-party Market API",
        adapter_key="",
        ready=False,
        source_kind="",
        markets=("tw",),
        credential_fields=("api_key",),
        description="待建立供應商專屬驗證、欄位映射及授權契約；目前不可啟用採集。",
    ),
))


def init_data_source_table(conn):
    """Create non-secret source metadata storage. No credential columns are allowed."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intelligence_data_sources (
            source_id TEXT PRIMARY KEY,
            provider_key TEXT NOT NULL,
            name TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            market TEXT NOT NULL,
            authorization_reference TEXT NOT NULL,
            authorization_attested INTEGER NOT NULL CHECK (authorization_attested = 1),
            interval_minutes INTEGER NOT NULL
                CHECK (interval_minutes >= 15 AND interval_minutes <= 10080),
            enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
            credentials_configured INTEGER NOT NULL CHECK (credentials_configured IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_intelligence_data_sources_enabled
        ON intelligence_data_sources(enabled, updated_at)
    """)


def _validate_endpoint(endpoint):
    """Accept only public-looking HTTPS DNS endpoints; network adapters must recheck DNS."""
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > 2048:
        raise ProviderRegistryError("https_endpoint_required")
    try:
        parsed = urlsplit(endpoint.strip())
        port = parsed.port
    except ValueError as exc:
        raise ProviderRegistryError("invalid_endpoint") from exc
    if (parsed.scheme != "https" or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or port not in (None, 443)
            or "\\" in parsed.path
            or any(ord(char) < 33 for char in endpoint)):
        raise ProviderRegistryError("invalid_endpoint")
    if any(part == ".." for part in parsed.path.split("/")):
        raise ProviderRegistryError("invalid_endpoint")
    host = parsed.hostname
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ProviderRegistryError("invalid_endpoint") from exc
    try:
        ipaddress.ip_address(ascii_host)
    except ValueError:
        pass
    else:
        raise ProviderRegistryError("endpoint_must_use_public_dns_hostname")
    labels = ascii_host.split(".")
    if (len(ascii_host) > 253 or len(labels) < 2
            or any(not label or len(label) > 63 or not HOST_LABEL_RE.fullmatch(label)
                   for label in labels)):
        raise ProviderRegistryError("invalid_endpoint")
    if ascii_host == "localhost" or ascii_host.endswith((".localhost", ".local", ".internal")):
        raise ProviderRegistryError("endpoint_must_use_public_dns_hostname")
    return endpoint.strip().rstrip("/")


def _validate_credentials(provider, credentials):
    if not isinstance(credentials, dict):
        raise ProviderRegistryError("invalid_credentials")
    if set(credentials) - set(provider.credential_fields):
        raise ProviderRegistryError("unknown_credential_field")
    cleaned = {}
    for field, value in credentials.items():
        if not isinstance(value, str) or len(value) > MAX_CREDENTIAL_LENGTH:
            raise ProviderRegistryError("invalid_credentials")
        value = value.strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ProviderRegistryError("invalid_credentials")
        if value:
            cleaned[field] = value
    return cleaned


def _keyring():
    try:
        import keyring
        backend = keyring.get_keyring()
        if float(getattr(backend, "priority", 0)) <= 0:
            raise RuntimeError("no secure credential backend")
        return keyring
    except Exception as exc:
        raise ProviderRegistryError("os_credential_store_unavailable", 503) from exc


def _credential_account(source_id):
    return "source:" + source_id


def _store_credentials(source_id, credentials):
    if not credentials:
        return
    encoded = json.dumps(credentials, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) > MAX_CREDENTIAL_BLOB_LENGTH:
        raise ProviderRegistryError("invalid_credentials")
    try:
        _keyring().set_password(SERVICE_NAME, _credential_account(source_id), encoded)
    except ProviderRegistryError:
        raise
    except Exception as exc:
        raise ProviderRegistryError("os_credential_store_unavailable", 503) from exc


def _load_credentials(source_id):
    try:
        encoded = _keyring().get_password(SERVICE_NAME, _credential_account(source_id))
        if not encoded:
            return {}
        if len(encoded) > MAX_CREDENTIAL_BLOB_LENGTH:
            raise ProviderRegistryError("invalid_stored_credentials", 503)
        credentials = json.loads(encoded)
        if not isinstance(credentials, dict):
            raise ProviderRegistryError("invalid_stored_credentials", 503)
        return credentials
    except ProviderRegistryError:
        raise
    except Exception as exc:
        raise ProviderRegistryError("os_credential_store_unavailable", 503) from exc


def _delete_credentials(source_id):
    try:
        keyring = _keyring()
        try:
            keyring.delete_password(SERVICE_NAME, _credential_account(source_id))
        except keyring.errors.PasswordDeleteError:
            pass
    except ProviderRegistryError:
        raise
    except Exception as exc:
        raise ProviderRegistryError("os_credential_store_unavailable", 503) from exc


def _row_dict(conn, source_id):
    cursor = conn.execute(
        """SELECT source_id, provider_key, name, endpoint, market,
                  authorization_reference, authorization_attested,
                  interval_minutes, enabled, credentials_configured,
                  created_at, updated_at
           FROM intelligence_data_sources WHERE source_id = ?""",
        (source_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise ProviderRegistryError("data_source_not_found", 404)
    return dict(zip((column[0] for column in cursor.description), row))


def _public_source(row, registry):
    provider = registry.get(row["provider_key"])
    return {
        "source_id": row["source_id"],
        "provider_key": provider.key,
        "provider_label": provider.label,
        "adapter_ready": provider.ready,
        "source_kind": provider.source_kind or None,
        "name": row["name"],
        "endpoint": row["endpoint"],
        "market": row["market"],
        "authorization_reference": row["authorization_reference"],
        "authorization_attested": bool(row["authorization_attested"]),
        "interval_minutes": row["interval_minutes"],
        "enabled": bool(row["enabled"]),
        "credentials_configured": bool(row["credentials_configured"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_data_sources(conn, *, registry=DEFAULT_REGISTRY):
    init_data_source_table(conn)
    cursor = conn.execute(
        """SELECT source_id, provider_key, name, endpoint, market,
                  authorization_reference, authorization_attested,
                  interval_minutes, enabled, credentials_configured,
                  created_at, updated_at
           FROM intelligence_data_sources ORDER BY created_at, source_id"""
    )
    columns = [column[0] for column in cursor.description]
    return [_public_source(dict(zip(columns, row)), registry) for row in cursor.fetchall()]


def get_data_source(conn, source_id, *, registry=DEFAULT_REGISTRY):
    init_data_source_table(conn)
    return _public_source(_row_dict(conn, source_id), registry)


def create_data_source(conn, payload, *, registry=DEFAULT_REGISTRY, now=None):
    """Create a source after explicit authorization attestation and safe validation."""
    if not isinstance(payload, dict):
        raise ProviderRegistryError("invalid_data_source")
    allowed = {
        "provider_key", "name", "endpoint", "market", "authorization_reference",
        "attested", "interval_minutes", "enabled", "credentials",
    }
    if set(payload) - allowed:
        raise ProviderRegistryError("unknown_data_source_field")
    provider = registry.get(payload.get("provider_key"))
    if not provider.ready:
        raise ProviderRegistryError("provider_adapter_not_implemented", 501)
    name = payload.get("name")
    if (not isinstance(name, str) or not name.strip()
            or len(name.strip()) > MAX_NAME_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in name)):
        raise ProviderRegistryError("invalid_data_source_name")
    endpoint = _validate_endpoint(payload.get("endpoint"))
    market = payload.get("market", "tw")
    if market not in provider.markets:
        raise ProviderRegistryError("unsupported_market")
    authorization_reference = payload.get("authorization_reference")
    if (not isinstance(authorization_reference, str)
            or not authorization_reference.strip()
            or len(authorization_reference.strip()) > MAX_AUTHORIZATION_REFERENCE_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in authorization_reference)):
        raise ProviderRegistryError("authorization_reference_required")
    if payload.get("attested") is not True:
        raise ProviderRegistryError("explicit_source_authorization_required")
    interval = payload.get("interval_minutes", 1440)
    if type(interval) is not int or not MIN_INTERVAL_MINUTES <= interval <= MAX_INTERVAL_MINUTES:
        raise ProviderRegistryError("invalid_interval_minutes")
    enabled = payload.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ProviderRegistryError("invalid_enabled_state")
    credentials = _validate_credentials(provider, payload.get("credentials", {}))
    if provider.adapter_key == "nexscope":
        from .nexscope import ENDPOINT
        if (endpoint != ENDPOINT or not credentials.get("api_key")
                or any(ord(c) < 33 or ord(c) > 126 for c in credentials["api_key"])
                or not 1 <= len(credentials.get("keyword", "")) <= 100):
            raise ProviderRegistryError("invalid_nexscope_configuration")
    if provider.adapter_key == "shopee_v2":
        from .shopee_v2 import HOST, tokens
        if endpoint != HOST or not {"partner_id", "partner_key", "shop_id", "code"} <= credentials.keys():
            raise ProviderRegistryError("shopee_credentials_or_endpoint_invalid")
        if credentials.get("orders", "no") not in ("yes", "no"):
            raise ProviderRegistryError("shopee_invalid_order_scope")
        credentials = tokens(credentials, initial=True)
    source_id = uuid.uuid4().hex
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    stored = False
    if credentials:
        _store_credentials(source_id, credentials)
        stored = True
    try:
        init_data_source_table(conn)
        with conn:
            conn.execute(
                """INSERT INTO intelligence_data_sources
                   (source_id, provider_key, name, endpoint, market,
                    authorization_reference, authorization_attested,
                    interval_minutes, enabled, credentials_configured,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
                (source_id, provider.key, name.strip(), endpoint, market,
                 authorization_reference.strip(), interval, int(enabled),
                 int(bool(credentials)), stamp, stamp),
            )
    except Exception:
        if stored:
            try:
                _delete_credentials(source_id)
            except ProviderRegistryError:
                pass
        raise
    return get_data_source(conn, source_id, registry=registry)


def load_source_credentials(conn, source_id, *, registry=DEFAULT_REGISTRY):
    """Internal adapter-only accessor. Never expose this result from an HTTP response."""
    source = get_data_source(conn, source_id, registry=registry)
    if not source["credentials_configured"]:
        return {}
    credentials = _load_credentials(source_id)
    if not credentials:
        raise ProviderRegistryError("stored_credentials_missing", 503)
    provider = registry.get(source["provider_key"])
    if provider.adapter_key == "shopee_v2":
        from dataclasses import replace
        required = ("partner_id", "partner_key", "shop_id", "access_token", "refresh_token", "expires_at")
        clean = _validate_credentials(replace(provider, credential_fields=required + ("orders",)), credentials)
        if not set(required) <= clean.keys():
            raise ProviderRegistryError("shopee_credentials_missing", 503)
        return clean
    return _validate_credentials(provider, credentials)


def set_source_enabled(conn, source_id, enabled, *, registry=DEFAULT_REGISTRY, now=None):
    if not isinstance(enabled, bool):
        raise ProviderRegistryError("invalid_enabled_state")
    source = get_data_source(conn, source_id, registry=registry)
    provider = registry.get(source["provider_key"])
    if enabled and not provider.ready:
        raise ProviderRegistryError("provider_adapter_not_implemented", 501)
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    with conn:
        conn.execute(
            "UPDATE intelligence_data_sources SET enabled = ?, updated_at = ? WHERE source_id = ?",
            (int(enabled), stamp, source_id),
        )
    return get_data_source(conn, source_id, registry=registry)


def delete_data_source(conn, source_id, *, registry=DEFAULT_REGISTRY):
    source = get_data_source(conn, source_id, registry=registry)
    old_credentials = {}
    if source["credentials_configured"]:
        old_credentials = _load_credentials(source_id)
        if not old_credentials:
            raise ProviderRegistryError("stored_credentials_missing", 503)
        _delete_credentials(source_id)
    try:
        with conn:
            conn.execute(
                "DELETE FROM intelligence_data_sources WHERE source_id = ?",
                (source_id,),
            )
    except Exception:
        if old_credentials:
            try:
                _store_credentials(source_id, old_credentials)
            except ProviderRegistryError:
                pass
        raise
    return {"deleted": True, "source_id": source_id}
