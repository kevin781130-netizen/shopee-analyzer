"""Regression tests for GPT computation handoff and local result persistence."""
import copy
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from intelligence.gpt_analysis import (
    get_analysis_dataset, get_gpt_analysis, list_gpt_analyses, save_gpt_analysis,
)
from intelligence.import_manual import import_manual


class GPTAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "app.db"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        self.row = dict(product_id="item-1", name="Fixture", price="120",
                        source_url="https://example.invalid/private?token=secret",
                        evidence_id="ev-1", observed_at=self.now.isoformat(),
                        sales_period="lifetime", sales=500)
        import_manual(self.conn, [self.row], now=self.now, attested=True)
        self.packet = get_analysis_dataset(
            self.conn, analysis_type="product_ranking", now=self.now)
        self.result = {
            "schema_version": 1, "summary": "Sample only",
            "assumptions": ["Cost unknown"], "risks": ["No monthly sales"],
            "items": [{
                "product_id": "item-1", "evidence_ids": ["ev-1"], "rank": 1,
                "reason": "Single observed product", "recommendation": "Review",
                "calculations": [{
                    "label": "Scenario", "formula": "120 - 80",
                    "inputs": [
                        {"label": "Price", "value": "120", "unit": "TWD", "basis": "dataset"},
                        {"label": "Cost", "value": "80", "unit": "TWD", "basis": "assumption"},
                    ],
                    "output": "40", "unit": "TWD",
                }],
            }],
        }

    def save(self, **changes):
        args = dict(request_id="req-1",
                    dataset_fingerprint=self.packet["dataset_fingerprint"],
                    analysis_type="product_ranking", result=self.result, now=self.now)
        args.update(changes)
        return save_gpt_analysis(self.conn, **args)

    def test_dataset_preserves_unknown_and_omits_url_secret(self):
        row = self.packet["items"][0]
        self.assertIsNone(row["monthly_sales"])
        self.assertEqual(row["sales_period"], "lifetime")
        self.assertEqual(row["source_origin"], "https://example.invalid")
        self.assertNotIn("secret", repr(self.packet))
        self.assertFalse(self.packet["coverage"]["cost_inputs_included"])

    def test_writeback_persists_and_does_not_touch_observations(self):
        before = self.conn.execute("SELECT * FROM intelligence_snapshots").fetchall()
        saved = self.save()
        self.assertEqual(saved["origin"], "gpt_generated")
        self.assertFalse(saved["arithmetic_verified"])
        with closing(sqlite3.connect(self.db)) as other:
            reread = get_gpt_analysis(other, saved["analysis_id"])
            self.assertEqual(reread, saved)
            self.assertEqual(list_gpt_analyses(other)["data"][0]["analysis_id"], saved["analysis_id"])
        self.assertEqual(before, self.conn.execute("SELECT * FROM intelligence_snapshots").fetchall())

    def test_idempotent_retry_and_conflict(self):
        saved = self.save()
        self.assertEqual(self.save(now=self.now + timedelta(days=1)), saved)
        changed = dict(self.result, summary="Different")
        with self.assertRaisesRegex(ValueError, "request_id_conflict"):
            self.save(result=changed)
        self.assertEqual(len(list_gpt_analyses(self.conn)["data"]), 1)

    def test_stale_and_unknown_dataset(self):
        with self.assertRaisesRegex(ValueError, "stale_dataset"):
            self.save(now=self.now + timedelta(minutes=16))
        with self.assertRaisesRegex(ValueError, "unknown_dataset"):
            self.save(dataset_fingerprint="a" * 64)

    def test_changed_latest_snapshot_is_rejected(self):
        now = self.now + timedelta(minutes=1)
        import_manual(self.conn, [dict(self.row, observed_at=now.isoformat(), price="130")],
                      now=now, attested=True)
        with self.assertRaisesRegex(ValueError, "dataset_observation_changed"):
            self.save(now=now)

    def test_bad_product_evidence_and_rank(self):
        for field, value in (("product_id", "other"), ("evidence_ids", ["fake"]), ("rank", 2)):
            bad = copy.deepcopy(self.result)
            bad["items"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.save(result=bad)
        self.assertEqual(list_gpt_analyses(self.conn)["data"], [])

    def test_numeric_bounds_and_schema(self):
        for value in ("NaN", "Infinity", "1e999", 1.2, float("nan"), True):
            bad = copy.deepcopy(self.result)
            bad["items"][0]["calculations"][0]["output"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.save(result=bad)
        with self.assertRaisesRegex(ValueError, "unsupported_schema_version"):
            self.save(result=dict(self.result, schema_version=2))
        with self.assertRaisesRegex(ValueError, "payload_too_large"):
            self.save(result=dict(self.result, summary="x" * 140000))

    def test_empty_packet_cannot_be_saved(self):
        packet = get_analysis_dataset(self.conn, analysis_type="product_ranking",
                                      now=self.now, offset=1)
        self.assertEqual(packet["status"], "unavailable")
        with self.assertRaisesRegex(ValueError, "empty_dataset"):
            self.save(dataset_fingerprint=packet["dataset_fingerprint"])

    def test_pagination_and_bounds(self):
        import_manual(self.conn, [dict(self.row, product_id="item-2", evidence_id="ev-2")],
                      now=self.now, attested=True)
        page = get_analysis_dataset(self.conn, analysis_type="market_research",
                                    now=self.now, limit=1)
        self.assertTrue(page["coverage"]["has_more"])
        self.assertEqual(page["coverage"]["next_offset"], 1)
        page2 = get_analysis_dataset(self.conn, analysis_type="market_research",
                                     now=self.now, limit=1, offset=1)
        self.assertNotEqual(page["items"][0]["product_id"], page2["items"][0]["product_id"])
        self.assertFalse(page2["coverage"]["has_more"])
        with self.assertRaises(ValueError):
            get_analysis_dataset(self.conn, analysis_type="market_research", now=self.now, limit=51)


if __name__ == "__main__":
    unittest.main()
