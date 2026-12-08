"""Offline v2 contract tests. No real credentials, seller requests or vault writes."""
from datetime import datetime, timezone
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from intelligence import shopee_v2 as api
from intelligence import provider_registry as registry
from intelligence.provider_adapter import refresh_data_source
from intelligence.source_runs import start_source_run, finish_source_run

CREDS = dict(partner_id="42", partner_key="secret", shop_id="99", code="one-time")
TOKEN = dict(access_token="access", refresh_token="rotate", expire_in=14400)
NOW = datetime.now(timezone.utc)


def catalog():
    return [{"region": "TW"},
            {"response": {"item": [{"item_id": 7}], "has_next_page": False}},
            {"request_id": "receipt", "response": {"item_list": [
                dict(item_id=7, item_status="NORMAL", item_name="fixture", has_model=False,
                     price_info=[dict(currency="TWD", current_price=199)])]}}]


class ShopeeTests(unittest.TestCase):
    def test_opt_in(self):
        subprocess.run([sys.executable, "-c", "from intelligence.provider_registry import DEFAULT_REGISTRY as r; "
                        "assert r.get('shopee_open_platform').adapter_key == 'shopee_v2'"],
                       env=dict(os.environ, SHOPEE_OPEN_PLATFORM_V2="1"), check=True)

    @patch.object(api.time, "time", return_value=1700000000)
    def test_signature_and_redirect(self, clock):
        url = api.signed({**CREDS, **TOKEN}, "/api/v2/product/get_item_list")
        self.assertEqual(parse_qs(urlsplit(url).query)["sign"],
                         ["1acd357fc595b22f0067f7544e615aabab7baa4148bcc4b9b08dce6804806800"])
        link = api.authorization_url("42", "secret", "https://example.org/callback")
        self.assertNotIn("secret", link)
        self.assertNotIn("access_token", link)
        with self.assertRaises(api.Error):
            api.authorization_url("42", "secret", "http://example.org")

    def test_token_request_and_rejection(self):
        with patch.object(api, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = json.dumps(TOKEN).encode()
            result = api.tokens(CREDS, True)
            self.assertNotIn("code", result)
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(req.data), dict(partner_id=42, shop_id=99, code="one-time"))
            self.assertNotIn("one-time", req.full_url)
            self.assertEqual(urlsplit(req.full_url).path, "/api/v2/auth/token/get")
            response.read.return_value = b'{"error":"error_auth","message":"secret"}'
            with self.assertRaisesRegex(api.Error, "^shopee_reauthorize$"):
                api.tokens(result)

    def test_wrong_shop_and_partial_results(self):
        for response in ({"region": "SG"}, {"region": "TW", "shop_id": 88}):
            with patch.object(api, "call", return_value=response), self.assertRaises(api.Error):
                api.collect(CREDS, NOW)
        answers = catalog()
        answers[-1]["response"]["item_list"] = []
        with patch.object(api, "call", side_effect=answers), self.assertRaises(api.Error):
            api.collect(CREDS, NOW)

    def test_paging_bounds(self):
        for orders, page in [(True, dict(order_list=[], more=True, next_cursor="same")),
                             (False, dict(item=[], has_next_page=True, next_offset=50))]:
            with patch.object(api, "call", return_value={"response": page}) as call:
                with self.assertRaisesRegex(api.Error, "incomplete_pagination"):
                    list(api.pages(CREDS, orders))
                self.assertEqual(call.call_count, 2)

    def test_models_and_no_implicit_orders(self):
        answers = catalog()
        answers[-1]["response"]["item_list"][0]["has_model"] = True
        answers.append({"request_id": "variants", "response": {"model": [
            dict(model_id=i, price_info=[dict(currency="TWD", current_price=i)]) for i in (3, 4)]}})
        with patch.object(api, "call", side_effect=answers):
            body, stats = api.collect(CREDS, NOW)
        self.assertEqual(stats, {})
        self.assertEqual([r["product_id"] for r in body["rows"]], ["shopee:tw:99:7:3", "shopee:tw:99:7:4"])

    def test_registry_rotation_orders_and_snapshot(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        from dataclasses import replace
        spec = replace(registry.DEFAULT_REGISTRY.get("shopee_open_platform"), ready=True,
                       adapter_key="shopee_v2", source_kind="authorized_api")
        providers = registry.ProviderRegistry([spec])
        vault = {}
        payload = dict(provider_key=spec.key, name="test", endpoint=api.HOST,
                       credentials=dict(CREDS, orders="yes"), attested=True,
                       enabled=True, authorization_reference="approval")
        answers = [dict(TOKEN, expire_in=90), dict(TOKEN, refresh_token="rotated"),
                   *catalog(), {"response": dict(order_list=[{"order_sn": "private-order"}],
                                                 more=True, next_cursor="cursor")},
                   {"response": dict(order_list=[{"order_sn": "private-order"}], more=False)}]
        with patch.object(api, "call", side_effect=answers) as call, \
                patch.object(registry, "_store_credentials", side_effect=vault.__setitem__), \
                patch.object(registry, "_load_credentials", side_effect=vault.get):
            with self.assertRaises(api.Error):
                registry.create_data_source(conn, dict(payload, endpoint="https://other.example.org"),
                                            registry=providers)
            call.assert_not_called()
            sid = registry.create_data_source(conn, payload, registry=providers)["source_id"]
            run = start_source_run(conn, sid, spec.key)
            result = refresh_data_source(conn, sid, registry=providers, now=NOW, run_id=run)
            finish_source_run(conn, run, status="success", inserted=result["inserted"], unchanged=0)
            self.assertEqual(call.call_args_list[1].args[1], "auth/access_token/get")
            self.assertEqual(call.call_args.kwargs["cursor"], "cursor")
            self.assertEqual(result["completed_orders_created_7d"], 1)
            self.assertEqual(vault[sid]["refresh_token"], "rotated")
            self.assertNotIn("code", vault[sid])
        row = json.loads(conn.execute("SELECT payload FROM intelligence_snapshots").fetchone()[0])
        self.assertEqual(row["source_kind"], "authorized_api")
        self.assertIsNone(row["sales"])
        dump = " ".join(conn.iterdump())
        for value in ("one-time", "secret", "rotated", "private-order"):
            self.assertNotIn(value, dump)
