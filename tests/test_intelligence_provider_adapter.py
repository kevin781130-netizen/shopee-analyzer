import sqlite3
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from intelligence.provider_adapter import refresh_data_source
from intelligence.provider_registry import (
    DEFAULT_REGISTRY,
    ProviderRegistry,
    ProviderRegistryError,
    ProviderSpec,
    create_data_source,
)
from intelligence.snapshot_store import latest_prices


class ProviderAdapterTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
        self.endpoint = "https://feed.example.com/v1/products"
        self.allowed_hosts = {"feed.example.com"}
        self.payload = {
            "provider_key": "authorized_json_feed",
            "name": "Authorized test feed",
            "endpoint": self.endpoint,
            "market": "tw",
            "authorization_reference": "permission-record-123",
            "attested": True,
            "interval_minutes": 60,
            "enabled": True,
            "credentials": {},
        }
        self.row = {
            "product_id": "adapter-item-1",
            "name": "Fixture product",
            "price": "199",
            "source_url": "https://shop.example.com/products/1",
            "evidence_id": "fixture-evidence-1",
            "observed_at": self.now.isoformat(),
            "market": "tw",
            "currency": "TWD",
            "sales_period": "unknown",
            "sales": None,
        }
        self.body = {"schema_version": 1, "rows": [self.row]}

    def create_source(self, **changes):
        payload = dict(self.payload)
        payload.update(changes)
        return create_data_source(self.conn, payload, now=self.now)

    def test_refresh_fetches_imports_and_returns_no_credentials(self):
        source = self.create_source()
        with patch(
            "intelligence.provider_adapter.load_source_credentials",
            return_value={"bearer_token": "secret-token"},
        ):
            with patch(
                "intelligence.provider_adapter.fetch_feed",
                return_value=self.body,
            ) as fetch:
                result = refresh_data_source(
                    self.conn,
                    source["source_id"],
                    now=self.now,
                    allowed_hosts=self.allowed_hosts,
                )
        fetch.assert_called_once_with(
            self.endpoint,
            token="secret-token",
            allowed_hosts=self.allowed_hosts,
        )
        self.assertEqual(result, {
            "source_id": source["source_id"],
            "provider_key": "authorized_json_feed",
            "inserted": 1,
            "unchanged": 0,
        })
        self.assertNotIn("secret-token", repr(result))
        latest = latest_prices(self.conn, now=self.now)
        self.assertEqual(latest["total"], 1)
        self.assertEqual(latest["data"][0]["product_id"], "adapter-item-1")
        self.assertEqual(
            latest["data"][0]["authorization_reference"],
            "permission-record-123",
        )
        self.assertEqual(latest["data"][0]["source_kind"], "authorized_api")

    def test_refresh_is_idempotent_for_the_same_observation(self):
        source = self.create_source()
        with patch("intelligence.provider_adapter.fetch_feed", return_value=self.body):
            first = refresh_data_source(
                self.conn, source["source_id"], now=self.now,
                allowed_hosts=self.allowed_hosts,
            )
            second = refresh_data_source(
                self.conn, source["source_id"], now=self.now,
                allowed_hosts=self.allowed_hosts,
            )
        self.assertEqual((first["inserted"], first["unchanged"]), (1, 0))
        self.assertEqual((second["inserted"], second["unchanged"]), (0, 1))
        self.assertEqual(latest_prices(self.conn, now=self.now)["total"], 1)

    def test_disabled_source_is_rejected_before_network_access(self):
        source = self.create_source(enabled=False)
        with patch("intelligence.provider_adapter.fetch_feed") as fetch:
            with self.assertRaisesRegex(
                ProviderRegistryError, "data_source_disabled"
            ):
                refresh_data_source(
                    self.conn, source["source_id"], now=self.now,
                    allowed_hosts=self.allowed_hosts,
                )
        fetch.assert_not_called()

    def test_naive_clock_is_rejected_before_network_access(self):
        source = self.create_source()
        with patch("intelligence.provider_adapter.fetch_feed") as fetch:
            with self.assertRaisesRegex(
                ProviderRegistryError, "aware_refresh_time_required"
            ):
                refresh_data_source(
                    self.conn, source["source_id"],
                    now=datetime(2026, 12, 7, 2, 0),
                    allowed_hosts=self.allowed_hosts,
                )
        fetch.assert_not_called()

    def test_unknown_adapter_is_fail_closed(self):
        custom = ProviderRegistry((
            ProviderSpec(
                key="custom_feed",
                label="Custom Feed",
                adapter_key="unimplemented_adapter",
                ready=True,
                source_kind="authorized_api",
                markets=("tw",),
                credential_fields=(),
                description="Test adapter that is not implemented",
            ),
        ))
        source = self.create_source(
            provider_key="custom_feed",
            registry=custom,
        ) if False else create_data_source(
            self.conn,
            dict(self.payload, provider_key="custom_feed"),
            registry=custom,
            now=self.now,
        )
        with patch("intelligence.provider_adapter.fetch_feed") as fetch:
            with self.assertRaisesRegex(
                ProviderRegistryError, "unsupported_provider_adapter"
            ):
                refresh_data_source(
                    self.conn, source["source_id"], now=self.now,
                    registry=custom, allowed_hosts=self.allowed_hosts,
                )
        fetch.assert_not_called()

    def test_invalid_batch_is_atomic(self):
        source = self.create_source()
        invalid = dict(self.row, product_id="adapter-item-2", price="0")
        body = {"schema_version": 1, "rows": [self.row, invalid]}
        with patch("intelligence.provider_adapter.fetch_feed", return_value=body):
            with self.assertRaises(ValueError):
                refresh_data_source(
                    self.conn, source["source_id"], now=self.now,
                    allowed_hosts=self.allowed_hosts,
                )
        self.assertEqual(latest_prices(self.conn, now=self.now)["total"], 0)

    def test_fetch_failure_does_not_write_snapshots(self):
        source = self.create_source()
        with patch(
            "intelligence.provider_adapter.fetch_feed",
            side_effect=ValueError("feed unavailable"),
        ):
            with self.assertRaisesRegex(ValueError, "feed unavailable"):
                refresh_data_source(
                    self.conn, source["source_id"], now=self.now,
                    allowed_hosts=self.allowed_hosts,
                )
        self.assertEqual(latest_prices(self.conn, now=self.now)["total"], 0)


if __name__ == "__main__":
    unittest.main()
