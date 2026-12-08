"""Execute a registered normalized JSON feed through the trusted ingest boundary."""
from datetime import datetime

from .source_runs import require_active_run
from .authorized_feed import fetch_feed, import_feed
from .provider_registry import (
    DEFAULT_REGISTRY,
    ProviderRegistryError,
    get_data_source,
    load_source_credentials,
)


def refresh_data_source(
    conn,
    source_id,
    *,
    now,
    registry=DEFAULT_REGISTRY,
    allowed_hosts=None,
    fetcher=None,
    run_id=None,
    paid_approved=False,
):
    """Fetch and append one enabled source; credentials never enter the result.

    The fetcher argument is an injectable test seam. Production callers should
    leave it unset so authorized_feed enforces HTTPS allowlisting and no redirects.
    """
    if (not isinstance(now, datetime) or now.tzinfo is None
            or now.utcoffset() is None):
        raise ProviderRegistryError("aware_refresh_time_required")

    source = get_data_source(conn, source_id, registry=registry)
    if not source["enabled"]:
        raise ProviderRegistryError("data_source_disabled", 409)
    if not source["authorization_attested"]:
        raise ProviderRegistryError("explicit_source_authorization_required")
    provider = registry.get(source["provider_key"])
    if not provider.ready:
        raise ProviderRegistryError("provider_adapter_not_implemented", 501)
    if provider.adapter_key not in ("normalized_json_v1", "shopee_v2", "nexscope"):
        raise ProviderRegistryError("unsupported_provider_adapter", 501)
    if provider.source_kind not in ("authorized_api", "licensed_provider"):
        raise ProviderRegistryError("unsupported_provider_source_kind", 501)

    credentials = load_source_credentials(conn, source_id, registry=registry)
    if provider.adapter_key == "nexscope":
        from .nexscope_review import stage
        return stage(conn, source_id, run_id, credentials, paid_approved)
    stats = {}
    if provider.adapter_key == "shopee_v2":
        import time
        from . import shopee_v2, provider_registry
        if source["endpoint"] != shopee_v2.HOST or run_id is None:
            raise ProviderRegistryError("shopee_registered_run_required")
        require_active_run(conn, source_id, run_id)
        if shopee_v2.number(credentials["expires_at"]) <= time.time() + 120:
            credentials = shopee_v2.tokens(credentials)
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                require_active_run(conn, source_id, run_id)
                get_data_source(conn, source_id, registry=registry)
                provider_registry._store_credentials(source_id, credentials)
        def check_owner():
            require_active_run(conn, source_id, run_id)
            if not get_data_source(conn, source_id, registry=registry)["enabled"]:
                raise ProviderRegistryError("data_source_disabled", 409)

        body, stats = shopee_v2.collect(credentials, now, check=check_owner)
    else:
        token = credentials.get("bearer_token", "")
        if not isinstance(token, str):
            raise ProviderRegistryError("invalid_stored_credentials", 503)

        transport = fetcher or fetch_feed
        body = transport(
            source["endpoint"],
            token=token,
            allowed_hosts=allowed_hosts,
        )
    if run_id is not None:
        # The route commits the snapshots and success receipt together.
        conn.execute("BEGIN IMMEDIATE")
        require_active_run(conn, source_id, run_id)
    result = import_feed(
        conn,
        body,
        caller_transaction=run_id is not None,
        now=now,
        source_kind=provider.source_kind,
        authorization_reference=source["authorization_reference"],
        attested=source["authorization_attested"],
    )
    return {
        **stats,
        "source_id": source_id,
        "provider_key": provider.key,
        "inserted": result["inserted"],
        "unchanged": result["unchanged"],
    }
