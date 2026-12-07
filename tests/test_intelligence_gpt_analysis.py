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
from intelligence.pricing import NUMERIC_FIELDS
from intelligence.selection import import_profiles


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


    def reviewed_fixture(self):
        now = self.now + timedelta(minutes=1)
        import_manual(self.conn, [dict(self.row, observed_at=now.isoformat(),
                                      evidence_id="ev-2", sales_period="30d", sales=50)],
                      now=now, attested=True)
        quote = dict.fromkeys(NUMERIC_FIELDS, "0")
        quote.update(sale_price="120", purchase_price_cny="60", fx_twd_per_cny="1",
                     target_margin_pct="10", cost_reference="private-cost-secret",
                     cost_as_of=now.isoformat())
        profile = dict(product_id="item-1", cohort="sample", comparable_count=3,
                       competition_reference="private-competition-secret",
                       competition_as_of=now.isoformat(), snapshot_evidence_id="ev-2",
                       snapshot_observed_at=now.isoformat(), quote=quote)
        import_profiles(self.conn, [profile], now=now, attested=True)
        return now, profile

    def test_v2_history_and_reviewed_inputs_roundtrip(self):
        now, _ = self.reviewed_fixture()
        packet = get_analysis_dataset(self.conn, analysis_type="margin", now=now)
        self.assertEqual(packet["schema_version"], 2)
        self.assertTrue(packet["coverage"]["history_included"])
        self.assertTrue(packet["coverage"]["cost_inputs_included"])
        self.assertTrue(packet["coverage"]["competition_included"])
        item = packet["items"][0]
        self.assertEqual(item["history"]["points"][0]["evidence_id"], "ev-1")
        self.assertIsNone(item["history"]["points"][0]["monthly_sales"])
        profile = item["reviewed_profile"]
        self.assertEqual(profile["cost"]["inputs"]["purchase_price_cny"], "60")
        self.assertEqual(profile["competition"]["comparable_count"], 3)
        self.assertNotIn("secret", repr(packet))
        result = copy.deepcopy(self.result)
        result["items"][0]["evidence_ids"] = [
            "ev-2", "ev-1", profile["cost"]["evidence_id"],
            profile["competition"]["evidence_id"],
        ]
        saved = self.save(request_id="v2", dataset_fingerprint=packet["dataset_fingerprint"],
                          analysis_type="margin", result=result, now=now)
        self.assertEqual(saved["dataset"]["items"][0], item)
        self.assertFalse(saved["arithmetic_verified"])

    def test_profile_change_invalidates_packet(self):
        now, profile = self.reviewed_fixture()
        packet = get_analysis_dataset(self.conn, analysis_type="margin", now=now)
        profile["comparable_count"] = 4
        import_profiles(self.conn, [profile], now=now, attested=True)
        with self.assertRaisesRegex(ValueError, "dataset_observation_changed"):
            self.save(dataset_fingerprint=packet["dataset_fingerprint"],
                      analysis_type="margin", now=now)

    def test_history_change_invalidates_packet(self):
        now, _ = self.reviewed_fixture()
        packet = get_analysis_dataset(self.conn, analysis_type="margin", now=now)
        older = self.now - timedelta(minutes=1)
        import_manual(self.conn, [dict(self.row, evidence_id="backfilled",
                                      observed_at=older.isoformat())], now=now, attested=True)
        with self.assertRaisesRegex(ValueError, "dataset_observation_changed"):
            self.save(dataset_fingerprint=packet["dataset_fingerprint"],
                      analysis_type="margin", now=now)

    def test_history_bounds_and_stale_profile(self):
        now, _ = self.reviewed_fixture()
        older = self.now - timedelta(hours=1)
        import_manual(self.conn, [dict(self.row, observed_at=older.isoformat(),
                                      evidence_id="older")], now=now, attested=True)
        packet = get_analysis_dataset(self.conn, analysis_type="margin", now=now, history_limit=1)
        self.assertTrue(packet["items"][0]["history"]["has_more"])
        with self.assertRaisesRegex(ValueError, "invalid_history_limit"):
            get_analysis_dataset(self.conn, analysis_type="margin", now=now, history_limit=21)
        with self.assertRaisesRegex(ValueError, "invalid_history_days"):
            get_analysis_dataset(self.conn, analysis_type="margin", now=now, history_days=91)
        later = now + timedelta(hours=25)
        import_manual(self.conn, [dict(self.row, observed_at=later.isoformat(),
                                      evidence_id="latest", sales_period="30d", sales=50)],
                      now=later, attested=True)
        packet = get_analysis_dataset(self.conn, analysis_type="margin", now=later)
        self.assertEqual(packet["items"][0]["reviewed_profile"]["status"], "stale_or_ineligible")
        self.assertIsNone(packet["items"][0]["reviewed_profile"]["cost"])
        self.assertFalse(packet["coverage"]["cost_inputs_included"])
        self.assertEqual(packet["items"][0]["history"]["points"][0]["freshness"], "historical")

    def test_byte_budget_paginates_without_dropping_product_evidence(self):
        # Each name is intentionally long, forcing a page below its requested limit.
        rows = [dict(self.row, product_id="large-" + str(i), evidence_id="large-" + str(i),
                     name="X" * 3000) for i in range(50)]
        import_manual(self.conn, rows, now=self.now, attested=True)
        page = get_analysis_dataset(self.conn, analysis_type="market_research",
                                    now=self.now, limit=50)
        self.assertLess(len(page["items"]), 50)
        self.assertEqual(page["coverage"]["next_offset"], len(page["items"]))
        self.assertTrue(page["coverage"]["has_more"])


if __name__ == "__main__":
    unittest.main()
