from datetime import datetime, timedelta, timezone
import json
import sqlite3
import unittest
from unittest.mock import patch

from intelligence.authorized_feed import import_feed, fetch_feed, validate_endpoint
from intelligence.snapshot_store import latest_prices


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.row = dict(product_id="shop-item", name="fixture", price="199",
                        source_url="https://example.invalid/item", evidence_id="ref1",
                        observed_at=self.now.isoformat(), market="tw", currency="TWD",
                        sales_period="unknown", sales=None)

    def put(self, *rows, **changes):
        opts = dict(now=self.now, source_kind="licensed_provider",
                    authorization_reference="test permission", attested=True)
        opts.update(changes)
        return import_feed(self.conn, {"schema_version":1,"rows":list(rows)}, **opts)

    def test_import_and_source_provenance(self):
        self.assertEqual(self.put(self.row), {"inserted":1,"unchanged":0})
        r = latest_prices(self.conn,now=self.now)["data"][0]
        self.assertEqual(r["source_kind"], "licensed_provider")
        self.assertEqual(r["authorization_reference"],"test permission")
        self.assertIsNone(r["monthly_sales"])

    def test_idempotent_and_conflict(self):
        self.put(self.row)
        self.assertEqual(self.put(self.row),{"inserted":0,"unchanged":1})
        with self.assertRaises(ValueError):
            self.put(dict(self.row,price="200"))
        self.assertEqual(latest_prices(self.conn,now=self.now)["data"][0]["price"],"199")

    def test_duplicate_does_not_delete_or_update(self):
        self.put(self.row)
        self.conn.executescript("""
          CREATE TRIGGER prohibit_delete BEFORE DELETE ON intelligence_snapshots
          BEGIN SELECT RAISE(ABORT,'append only'); END;
          CREATE TRIGGER prohibit_update BEFORE UPDATE ON intelligence_snapshots
          BEGIN SELECT RAISE(ABORT,'append only'); END;
        """)
        self.assertEqual(self.put(self.row), {"inserted":0,"unchanged":1})

    def test_approval_required(self):
        for kw in (dict(attested=False),dict(source_kind="manual"),dict(authorization_reference="")):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.put(self.row,**kw)

    def test_no_fabricated_monthly_sales(self):
        self.put(dict(self.row,sales_period="lifetime",sales=1000))
        self.assertIsNone(latest_prices(self.conn,now=self.now)["data"][0]["monthly_sales"])

    def test_stale_future_and_wrong_market(self):
        for changes in (dict(observed_at=(self.now-timedelta(hours=25)).isoformat()),
                        dict(observed_at=(self.now+timedelta(seconds=1)).isoformat()),
                        dict(market="sg"),dict(currency="CNY"),dict(evidence_verified=True)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.put(dict(self.row,**changes))

    def test_batch_rollback(self):
        self.put(self.row)
        with self.assertRaises(ValueError):
            self.put(dict(self.row,product_id="new"),dict(self.row,price="0"))
        self.assertEqual(latest_prices(self.conn,now=self.now)["total"],1)

    def test_endpoint(self):
        for endpoint in ("http://example.invalid/feed","https://a:b@example.invalid/",
                         "https://example.invalid/?token=x","https://example.invalid/#secret"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                validate_endpoint(endpoint)
        self.assertEqual(validate_endpoint("https://example.invalid/feed"),"https://example.invalid/feed")

    @patch("intelligence.authorized_feed.urllib.request.build_opener")
    def test_fetch_contract(self, mock):
        response=mock.return_value.open.return_value.__enter__.return_value
        response.status=200
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=json.dumps({"schema_version":1,"rows":[self.row]}).encode()
        self.assertEqual(fetch_feed("https://example.invalid/feed",token="fixture")["rows"],[self.row])
        req=mock.return_value.open.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"),"Bearer fixture")
        self.assertEqual(req.get_method(),"GET")
