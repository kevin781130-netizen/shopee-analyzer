import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from intelligence.import_manual import import_manual
from intelligence.price_history import market_summary, product_history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.row = dict(product_id="a", name="fixture", price="100",
                        source_url="https://example.invalid/item", evidence_id="fixture",
                        observed_at=self.now.isoformat(), sales_period="unknown", sales=None)

    def add(self, pid, price, hours=0):
        when = self.now - timedelta(hours=hours)
        row = dict(self.row, product_id=pid, price=price, observed_at=when.isoformat())
        import_manual(self.conn, [row], now=when, attested=True)

    def market(self, **kwargs):
        return market_summary(self.conn, now=self.now, **kwargs)

    def test_empty(self):
        from intelligence.snapshot_store import init_snapshot_table
        init_snapshot_table(self.conn)
        self.assertEqual(self.market()["status"], "unavailable")
        self.assertIsNone(self.market()["min_price"])

    def test_history_window_and_limit(self):
        self.add("a", "80", 800)
        self.add("a", "90", 48)
        self.add("a", "100")
        self.add("b", "500")
        r = product_history(self.conn, product_id="a", now=self.now, days=30, limit=1)
        self.assertEqual(r["total"], 2)
        self.assertEqual(r["data"][0]["price"], "100")

    def test_changes_and_distribution(self):
        for pid, before, after in (("a","80","100"),("b","250","200"),("c","500","500")):
            self.add(pid, before, 48)
            self.add(pid, after)
        self.add("d", "99.99")
        self.add("stale", "2000", 25)
        r = self.market(limit=1)
        self.assertEqual(r["sample_count"], 4)
        self.assertEqual(r["excluded"], 1)
        self.assertEqual(r["comparable_count"], 3)
        self.assertEqual((r["up_count"],r["down_count"],r["unchanged_count"]), (1,1,1))
        self.assertEqual(r["uncompared_count"], 1)
        self.assertEqual(r["changes_total"], 2)
        self.assertEqual(len(r["changes"]), 1)
        self.assertEqual(r["changes"][0]["change_pct"], "25.00")
        self.assertEqual([b["count"] for b in r["distribution"]], [1,1,1,0,1,0])
        self.assertEqual(r["min_price"], "99.99")

    def test_no_fallback_to_older_predecessor(self):
        self.add("a", "80", 72)
        self.add("a", "90", 48)
        self.add("a", "100")
        self.conn.execute("UPDATE intelligence_snapshots SET payload='{}' WHERE observed_at=?", ((self.now-timedelta(hours=48)).isoformat(timespec="microseconds"),))
        r = self.market()
        self.assertEqual(r["comparable_count"], 0)
        self.assertEqual(r["sample_count"], 1)

    def test_latest_invalid_excluded(self):
        self.add("a", "80", 2)
        self.add("a", "100")
        self.conn.execute("UPDATE intelligence_snapshots SET payload='{}' WHERE observed_at=?", (self.now.isoformat(timespec="microseconds"),))
        self.assertEqual(self.market()["sample_count"], 0)

    def test_previous_outside_window(self):
        self.add("a", "80", 192)
        self.add("a", "100")
        self.assertEqual(self.market(days=7)["comparable_count"], 0)
        self.assertEqual(self.market(days=30)["comparable_count"], 1)

    def test_decimal_bounds(self):
        for price in ("0.0000001", "1e100", "10000000000"):
            with self.subTest(price=price), self.assertRaises(ValueError):
                self.add("a", price)
