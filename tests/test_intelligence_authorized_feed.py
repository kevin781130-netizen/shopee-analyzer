from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
import unittest
from threading import Thread
from urllib.error import HTTPError
from unittest.mock import patch

from intelligence.authorized_feed import NoRedirect, import_feed, fetch_feed, validate_endpoint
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
        allowed = {"example.invalid"}
        for endpoint in ("http://example.invalid/feed","https://a:b@example.invalid/",
                         "https://example.invalid/?token=x","https://example.invalid/#secret",
                         "https://example.invalid:8443/feed"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                validate_endpoint(endpoint, allowed_hosts=allowed)
        self.assertEqual(
            validate_endpoint("https://EXAMPLE.INVALID/feed", allowed_hosts={"EXAMPLE.INVALID"}),
            "https://EXAMPLE.INVALID/feed",
        )
        for hosts in ({"*.invalid"}, {"example.invalid.evil"}, {"evil-example.invalid"},
                      {"https://example.invalid"}, {"example.invalid:443"}, {"127.0.0.1"}):
            with self.subTest(hosts=hosts), self.assertRaises(ValueError):
                validate_endpoint("https://example.invalid/feed", allowed_hosts=hosts)
        with patch.dict("os.environ", {"SHOPEE_FEED_ALLOWED_HOSTS": ""}):
            with self.assertRaises(ValueError):
                validate_endpoint("https://example.invalid/feed")
        with patch.dict("os.environ", {
            "SHOPEE_FEED_ALLOWED_HOSTS": "provider.invalid, example.invalid"
        }):
            self.assertEqual(
                validate_endpoint("https://example.invalid/feed"),
                "https://example.invalid/feed",
            )

    @patch("intelligence.authorized_feed.urllib.request.build_opener")
    def test_unapproved_host_rejected_before_request_or_token_use(self, mock):
        with self.assertRaisesRegex(ValueError, "not allowlisted"):
            fetch_feed(
                "https://attacker.invalid/collect",
                token="must-not-leak",
                allowed_hosts={"provider.invalid"},
            )
        mock.assert_not_called()

    def test_redirect_does_not_forward_bearer_token(self):
        target_authorization = []

        class TargetHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                target_authorization.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"schema_version":1,"rows":[]}')

            def log_message(self, *_args):
                pass

        target = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
        target_thread = Thread(target=target.serve_forever, daemon=True)
        target_thread.start()

        class RedirectHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header(
                    "Location",
                    "http://127.0.0.1:%d/collect" % target.server_port,
                )
                self.end_headers()

            def log_message(self, *_args):
                pass

        redirect = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        redirect_thread = Thread(target=redirect.serve_forever, daemon=True)
        redirect_thread.start()
        try:
            with patch("intelligence.authorized_feed.validate_endpoint",
                       side_effect=lambda endpoint, **_kwargs: endpoint):
                with self.assertRaises(HTTPError):
                    fetch_feed(
                        "http://127.0.0.1:%d/feed" % redirect.server_port,
                        token="must-not-leak",
                    )
            self.assertEqual(target_authorization, [])
            self.assertIsNone(NoRedirect().redirect_request(
                None, None, 302, "Found", {}, "https://attacker.invalid/collect"
            ))
        finally:
            redirect.shutdown()
            target.shutdown()
            redirect.server_close()
            target.server_close()
            redirect_thread.join(timeout=2)
            target_thread.join(timeout=2)

    @patch("intelligence.authorized_feed.urllib.request.build_opener")
    def test_fetch_contract(self, mock):
        response=mock.return_value.open.return_value.__enter__.return_value
        response.status=200
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=json.dumps({"schema_version":1,"rows":[self.row]}).encode()
        self.assertEqual(
            fetch_feed("https://example.invalid/feed", token="fixture",
                       allowed_hosts={"example.invalid"})["rows"],
            [self.row],
        )
        req=mock.return_value.open.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"),"Bearer fixture")
        self.assertEqual(req.get_method(),"GET")
        handlers = mock.call_args.args
        self.assertEqual(len(handlers), 2)
        self.assertIsInstance(handlers[1], NoRedirect)
