import sqlite3
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from intelligence import provider_registry as registry


class ProviderRegistryTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
        self.payload = {
            "provider_key": "authorized_json_feed",
            "name": "My authorized feed",
            "endpoint": "https://feed.example.com/v1/products",
            "market": "tw",
            "authorization_reference": "Shopee API permission record #123",
            "attested": True,
            "interval_minutes": 60,
            "enabled": False,
            "credentials": {},
        }

    def create(self, **changes):
        payload = dict(self.payload)
        payload.update(changes)
        return registry.create_data_source(self.conn, payload, now=self.now)

    def test_builtin_registry_respects_shopee_opt_in(self):
        providers = {item["key"]: item for item in registry.DEFAULT_REGISTRY.list()}
        self.assertTrue(providers["authorized_json_feed"]["ready"])
        self.assertTrue(providers["licensed_json_feed"]["ready"])
        self.assertEqual(
            providers["authorized_json_feed"]["adapter_key"],
            "normalized_json_v1",
        )
        self.assertEqual(providers["shopee_open_platform"]["ready"], registry.SHOPEE_ENABLED)
        self.assertFalse(providers["third_party_market_api"]["ready"])
        self.assertEqual(providers["shopee_open_platform"]["adapter_key"],
                         "shopee_v2" if registry.SHOPEE_ENABLED else None)

    def test_registry_rejects_duplicate_and_invalid_provider_definitions(self):
        spec = registry.ProviderSpec(
            key="fixture_feed",
            label="Fixture Feed",
            adapter_key="normalized_json_v1",
            ready=True,
            source_kind="authorized_api",
            markets=("tw",),
            credential_fields=("bearer_token",),
            description="Fixture",
        )
        custom = registry.ProviderRegistry((spec,))
        with self.assertRaisesRegex(registry.ProviderRegistryError, "duplicate_provider_key"):
            custom.register(spec)
        invalid = registry.ProviderSpec(
            key="Bad Key",
            label="Bad",
            adapter_key="",
            ready=False,
            source_kind="",
            markets=("tw",),
            credential_fields=(),
            description="Invalid",
        )
        with self.assertRaisesRegex(registry.ProviderRegistryError, "invalid_provider_key"):
            custom.register(invalid)

    def test_endpoint_requires_https_public_dns_and_safe_url_shape(self):
        self.assertEqual(
            registry._validate_endpoint("https://feed.example.com/v1/products/"),
            "https://feed.example.com/v1/products",
        )
        invalid = (
            "http://feed.example.com/v1",
            "https://user:pass@feed.example.com/v1",
            "https://feed.example.com/v1?api_key=secret",
            "https://feed.example.com/v1#fragment",
            "https://feed.example.com:8443/v1",
            "https://127.0.0.1/v1",
            "https://10.0.0.2/v1",
            "https://localhost/v1",
            "https://api.local/v1",
            "https://feed.example.com/a/../b",
            "https://*.example.com/v1",
        )
        for endpoint in invalid:
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(registry.ProviderRegistryError):
                    registry._validate_endpoint(endpoint)

    def test_creation_requires_explicit_authorization_attestation(self):
        for attested in (False, None, 1, "yes"):
            with self.subTest(attested=attested):
                with self.assertRaisesRegex(
                    registry.ProviderRegistryError,
                    "explicit_source_authorization_required",
                ):
                    self.create(attested=attested)

    def test_pending_provider_cannot_be_created_or_enabled(self):
        with self.assertRaisesRegex(
            registry.ProviderRegistryError,
            "provider_adapter_not_implemented",
        ):
            self.create(provider_key="third_party_market_api")
        with self.assertRaisesRegex(registry.ProviderRegistryError,
                                    "shopee_credentials_or_endpoint_invalid" if registry.SHOPEE_ENABLED
                                    else "provider_adapter_not_implemented"):
            self.create(provider_key="shopee_open_platform")

    def test_source_validation_rejects_unknown_fields_and_bad_intervals(self):
        with self.assertRaisesRegex(registry.ProviderRegistryError, "unknown_data_source_field"):
            self.create(api_secret="must-not-be-accepted")
        for interval in (True, 0, 14, 10081, "60"):
            with self.subTest(interval=interval):
                with self.assertRaisesRegex(
                    registry.ProviderRegistryError,
                    "invalid_interval_minutes",
                ):
                    self.create(interval_minutes=interval)
        with self.assertRaisesRegex(registry.ProviderRegistryError, "authorization_reference_required"):
            self.create(authorization_reference="")

    def test_credentials_are_isolated_per_source_and_never_written_to_sqlite(self):
        vault = {}

        def store(source_id, credentials):
            vault[source_id] = dict(credentials)

        def load(source_id):
            return dict(vault.get(source_id, {}))

        with patch.object(registry, "_store_credentials", side_effect=store):
            first = self.create(credentials={"bearer_token": "secret-one"})
            second = self.create(
                name="Second feed",
                endpoint="https://other.example.com/feed",
                credentials={"bearer_token": "secret-two"},
            )
        self.assertNotEqual(first["source_id"], second["source_id"])
        self.assertTrue(first["credentials_configured"])
        self.assertNotIn("bearer_token", first)
        with patch.object(registry, "_load_credentials", side_effect=load):
            self.assertEqual(
                registry.load_source_credentials(self.conn, first["source_id"]),
                {"bearer_token": "secret-one"},
            )
            self.assertEqual(
                registry.load_source_credentials(self.conn, second["source_id"]),
                {"bearer_token": "secret-two"},
            )
        rows = self.conn.execute(
            "SELECT * FROM intelligence_data_sources"
        ).fetchall()
        self.assertNotIn("secret-one", repr(rows))
        self.assertNotIn("secret-two", repr(rows))
        columns = {
            row[1] for row in self.conn.execute(
                "PRAGMA table_info(intelligence_data_sources)"
            )
        }
        self.assertNotIn("api_key", columns)
        self.assertNotIn("token", columns)
        self.assertNotIn("credentials", columns)

    def test_credentials_reject_unknown_fields_and_control_characters(self):
        with self.assertRaisesRegex(registry.ProviderRegistryError, "unknown_credential_field"):
            self.create(credentials={"api_key": "not-a-bearer-token"})
        with self.assertRaisesRegex(registry.ProviderRegistryError, "invalid_credentials"):
            self.create(credentials={"bearer_token": "secret\nforbidden"})

    def test_multiple_sources_list_without_exposing_credentials(self):
        vault = {}

        with patch.object(
            registry, "_store_credentials",
            side_effect=lambda source_id, value: vault.__setitem__(source_id, dict(value)),
        ):
            self.create(credentials={"bearer_token": "top-secret"})
            self.create(
                provider_key="licensed_json_feed",
                name="Licensed provider",
                endpoint="https://licensed.example.com/catalog",
                authorization_reference="Provider license LIC-2026-1",
            )
        sources = registry.list_data_sources(self.conn)
        self.assertEqual(len(sources), 2)
        self.assertEqual(
            {item["provider_key"] for item in sources},
            {"authorized_json_feed", "licensed_json_feed"},
        )
        self.assertEqual(sum(item["credentials_configured"] for item in sources), 1)
        self.assertNotIn("top-secret", repr(sources))
        self.assertNotIn("'bearer_token':", repr(sources))

    def test_public_feed_can_be_created_without_credentials(self):
        source = self.create()
        self.assertFalse(source["credentials_configured"])
        self.assertEqual(
            registry.load_source_credentials(self.conn, source["source_id"]),
            {},
        )

    def test_enable_disable_and_delete_source(self):
        vault = {}

        with patch.object(
            registry, "_store_credentials",
            side_effect=lambda source_id, value: vault.__setitem__(source_id, dict(value)),
        ):
            with patch.object(
                registry, "_load_credentials",
                side_effect=lambda source_id: dict(vault.get(source_id, {})),
            ):
                with patch.object(
                    registry, "_delete_credentials",
                    side_effect=lambda source_id: vault.pop(source_id, None),
                ):
                    source = self.create(credentials={"bearer_token": "secret"})
                    enabled = registry.set_source_enabled(
                        self.conn, source["source_id"], True, now=self.now
                    )
                    self.assertTrue(enabled["enabled"])
                    disabled = registry.set_source_enabled(
                        self.conn, source["source_id"], False, now=self.now
                    )
                    self.assertFalse(disabled["enabled"])
                    result = registry.delete_data_source(self.conn, source["source_id"])
        self.assertEqual(result, {"deleted": True, "source_id": source["source_id"]})
        self.assertEqual(vault, {})
        with self.assertRaisesRegex(registry.ProviderRegistryError, "data_source_not_found"):
            registry.get_data_source(self.conn, source["source_id"])

    def test_enabled_state_requires_boolean(self):
        source = self.create()
        with self.assertRaisesRegex(registry.ProviderRegistryError, "invalid_enabled_state"):
            registry.set_source_enabled(self.conn, source["source_id"], 1)

    def test_failed_database_insert_cleans_up_os_credential(self):
        registry.init_data_source_table(self.conn)
        self.conn.execute("""
            CREATE TRIGGER reject_source BEFORE INSERT ON intelligence_data_sources
            BEGIN SELECT RAISE(ABORT, 'fixture insert failure'); END
        """)
        removed = []
        with patch.object(registry, "_store_credentials") as store:
            with patch.object(
                registry, "_delete_credentials",
                side_effect=lambda source_id: removed.append(source_id),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.create(credentials={"bearer_token": "secret"})
        store.assert_called_once()
        self.assertEqual(removed, [store.call_args.args[0]])


if __name__ == "__main__":
    unittest.main()
