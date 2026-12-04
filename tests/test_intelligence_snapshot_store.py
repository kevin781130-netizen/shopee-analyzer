import json
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from intelligence.import_manual import import_manual
from intelligence.snapshot_store import latest_prices


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.row = dict(product_id="shop1-item1", name="fixture", price="123.45",
                        source_url="https://example.invalid/1", evidence_id="fixture",
                        observed_at=self.now.isoformat(), sales_period="lifetime", sales=500)

    def insert(self, *rows):
        return import_manual(self.conn, list(rows), now=self.now, attested=True)

    def test_price_without_monthly_sales(self):
        self.insert(self.row)
        result = latest_prices(self.conn, now=self.now)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["data"][0]["price"], "123.45")
        self.assertIsNone(result["data"][0]["monthly_sales"])
        self.assertEqual(result["data"][0]["recommendation_status"], "unavailable")

    def test_old_data_is_excluded(self):
        self.insert(self.row)
        self.assertEqual(latest_prices(self.conn, now=self.now + timedelta(hours=25))["total"], 0)

    def test_latest_and_decimal(self):
        older = dict(self.row, observed_at=(self.now - timedelta(hours=1)).isoformat(), price="200")
        self.insert(older, self.row)
        self.assertEqual(latest_prices(self.conn, now=self.now)["data"][0]["price"], "123.45")

    def test_corrupted_latest_no_fallback(self):
        older = dict(self.row, observed_at=(self.now - timedelta(hours=1)).isoformat())
        self.insert(older, self.row)
        self.conn.execute("UPDATE intelligence_snapshots SET payload=? WHERE observed_at=(SELECT MAX(observed_at) FROM intelligence_snapshots)", (json.dumps({}),))
        self.assertEqual(latest_prices(self.conn, now=self.now)["total"], 0)

    def test_requires_operator_review(self):
        with self.assertRaises(ValueError):
            import_manual(self.conn, [self.row], now=self.now, attested=False)

    def test_rejects_self_asserted_flags(self):
        with self.assertRaises(ValueError):
            self.insert(dict(self.row, evidence_verified=True))

    def test_atomic_batch(self):
        self.insert(self.row)
        other = dict(self.row, product_id="other")
        with self.assertRaises(ValueError):
            self.insert(other, dict(other, price="NaN"))
        self.assertEqual(latest_prices(self.conn, now=self.now)["total"], 1)

    def test_duplicate_rejected(self):
        self.insert(self.row)
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert(self.row)

    def test_legacy_rows_not_visible(self):
        self.conn.execute("CREATE TABLE products(id INTEGER PRIMARY KEY, price_twd REAL)")
        self.conn.execute("INSERT INTO products VALUES (1, 999)")
        self.insert(self.row)
        self.assertEqual(latest_prices(self.conn, now=self.now)["total"], 1)
        self.assertEqual(self.conn.execute("SELECT price_twd FROM products").fetchone()[0], 999)


if __name__ == "__main__":
    unittest.main()
