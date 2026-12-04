import json
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from intelligence.import_manual import import_manual
from intelligence.pricing import NUMERIC_FIELDS
from intelligence.selection import init_profiles, import_profiles, rank_products
from intelligence.local_ai import explain_rank


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        from intelligence.snapshot_store import init_snapshot_table
        init_snapshot_table(self.conn)
        init_profiles(self.conn)

    def fixture(self, pid="a", cohort="test", sales=250, count=50):
        stamp = self.now.isoformat()
        import_manual(self.conn, [dict(product_id=pid, name=pid, price="200",
                      source_url="https://example.invalid/item", evidence_id="e"+pid,
                      observed_at=stamp, sales_period="30d", sales=sales)],
                      now=self.now, attested=True)
        q = dict.fromkeys(NUMERIC_FIELDS,"0")
        q.update(sale_price="200", purchase_price_cny="140", fx_twd_per_cny="1",
                 platform_fee_pct="10", target_margin_pct="10",
                 cost_reference="fixture", cost_as_of=stamp)
        return dict(product_id=pid, cohort=cohort, comparable_count=count,
                    competition_reference="fixture", competition_as_of=stamp,
                    snapshot_evidence_id="e"+pid, snapshot_observed_at=stamp, quote=q)

    def put(self, *rows):
        return import_profiles(self.conn, list(rows), now=self.now, attested=True)

    def rank(self, **kw):
        return rank_products(self.conn, cohort="test", now=self.now, **kw)

    def test_score_and_cohort(self):
        a = self.fixture()
        b = self.fixture("b", sales=500, count=0)
        c = self.fixture("c", cohort="other")
        self.put(a,b,c)
        r = self.rank()
        self.assertEqual(r["total"],2)
        self.assertEqual([x["product_id"] for x in r["data"]],["b","a"])
        self.assertEqual(r["data"][1]["score"],"50.00")
        self.assertEqual(r["data"][0]["score"],"80.00")

    def test_no_profile_no_rank(self):
        self.fixture()
        self.assertEqual(self.rank()["status"],"unavailable")

    def test_stale_evidence(self):
        a=self.fixture()
        a["competition_as_of"]=(self.now-timedelta(hours=25)).isoformat()
        with self.assertRaises(ValueError):
            self.put(a)

    def test_price_mismatch_and_missing_cost(self):
        a=self.fixture()
        a["quote"]["sale_price"]="201"
        with self.assertRaises(ValueError):
            self.put(a)
        a["quote"]["sale_price"]="200"
        del a["quote"]["ad_cost"]
        with self.assertRaises(ValueError):
            self.put(a)

    def test_target_margin_and_zero_sales(self):
        a=self.fixture()
        a["quote"]["target_margin_pct"]="30"
        with self.assertRaises(ValueError):
            self.put(a)
        with self.assertRaises(ValueError):
            self.put(self.fixture("b",sales=0))

    def test_changed_snapshot_requires_new_review(self):
        self.put(self.fixture())
        later=self.now+timedelta(minutes=1)
        import_manual(self.conn,[dict(product_id="a",name="a",price="200",source_url="https://example.invalid/item",
                     evidence_id="e2",observed_at=later.isoformat(),sales_period="30d",sales=250)],
                     now=later,attested=True)
        self.assertEqual(rank_products(self.conn,cohort="test",now=later)["total"],0)

    def test_batch_rollback(self):
        a=self.fixture()
        b=self.fixture("b")
        b["competition_reference"]=""
        with self.assertRaises(ValueError):
            self.put(a,b)
        self.assertEqual(self.rank()["total"],0)

    def test_ai_disabled_and_empty(self):
        with patch.dict("os.environ",{"SHOPEE_LMSTUDIO_MODEL":""}):
            self.assertEqual(explain_rank(self.rank())["reason"],"model_not_configured")
        with patch.dict("os.environ",{"SHOPEE_LMSTUDIO_MODEL":"test"}):
            self.assertEqual(explain_rank(self.rank())["reason"],"no_eligible_candidates")

    @patch("intelligence.local_ai.http.client.HTTPConnection")
    def test_ai_uses_loopback_and_metrics_only(self, mock_conn):
        self.put(self.fixture())
        r=self.rank()
        response=mock_conn.return_value.getresponse.return_value
        response.status=200
        response.read.return_value=json.dumps({"choices":[{"message":{"content":"test commentary"}}]}).encode()
        with patch.dict("os.environ",{"SHOPEE_LMSTUDIO_MODEL":"test","SHOPEE_LMSTUDIO_TOKEN":""}):
            self.assertEqual(explain_rank(r)["status"],"available")
        mock_conn.assert_called_once_with("127.0.0.1",1234,timeout=30)
        args=mock_conn.return_value.request.call_args
        self.assertEqual(args.args[:2],("POST","/v1/chat/completions"))
        self.assertNotIn("example.invalid",args.kwargs["body"].decode())
        self.assertNotIn("product_id",args.kwargs["body"].decode())
        self.assertEqual(r["data"][0]["score"],"50.00")
