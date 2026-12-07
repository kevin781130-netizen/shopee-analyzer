"""Backend integration tests; run with existing FastAPI requirements + httpx."""
from contextlib import closing
import importlib.util
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from intelligence.import_manual import import_manual

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "selekt" / "selekt-frontend"


class BackendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test.db"
        env = patch.dict(os.environ, {"SELEKT_DB_PATH": str(self.db), "SELEKT_LICENSE_SECRET": "", "SHOPEE_OPERATOR_TOKEN": "a" * 64})
        env.start()
        self.addCleanup(env.stop)
        sys.path.insert(0, str(FRONTEND))
        self.addCleanup(lambda: sys.path.remove(str(FRONTEND)))
        spec = importlib.util.spec_from_file_location("intelligence_backend_fixture", FRONTEND / "main.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.client = TestClient(self.module.app, base_url="http://127.0.0.1:8002",
                                    client=("127.0.0.1", 8002))

    def test_no_seed_legacy_block_and_no_public_write(self):
        with closing(sqlite3.connect(self.db)) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(tables, {
                "intelligence_snapshots", "intelligence_profiles",
                "intelligence_ai_settings", "intelligence_data_sources",
                "intelligence_data_source_runs",
                "intelligence_gpt_datasets", "intelligence_gpt_analyses",
            })
        self.assertEqual(self.client.get("/api/v1/intelligence/snapshots").json()["total"], 0)
        for path in ("products", "dashboard/summary", "radar/categories", "trend/ranking",
                     "competitors/list", "profit/exchange_rate"):
            self.assertEqual(self.client.get("/api/v1/" + path).status_code, 503)
        self.assertEqual(self.client.post("/api/v1/import/from-shopee", json={}).status_code, 503)
        self.assertEqual(self.client.post("/api/v1/intelligence/snapshots", json={}).status_code, 503)
        self.assertIn("經本機操作員審查", self.client.get("/ui").text)


    def test_chatgpt_account_routes_require_operator_and_consent(self):
        from intelligence import chatgpt_account as account
        base = "/api/v1/intelligence/chatgpt/"
        profile = "b" * 32
        headers = {"X-Operator-Token": "a" * 64, "Origin": "http://127.0.0.1:8002"}
        body = {"profile": profile, "model": "fixture-model", "analysis_type": "margin",
                "limit": 20, "consent": True}
        with patch.object(account, "analyze", return_value={"analysis_id": "saved-fixture"}) as run:
            self.assertEqual(self.client.post(base + "analyze", json=body).status_code, 403)
            self.assertEqual(self.client.post(base + "analyze", headers=headers,
                                             json=dict(body, consent=False)).status_code, 422)
            self.assertEqual(self.client.post(base + "analyze", headers=headers,
                                             json=dict(body, limit=True)).status_code, 422)
            run.assert_not_called()
            response = self.client.post(base + "analyze", headers=headers, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {"analysis_id": "saved-fixture"})
            self.assertEqual(run.call_args.kwargs["expected_profile"], profile)
            self.assertEqual(run.call_args.kwargs["model"], "fixture-model")
            self.assertEqual(run.call_count, 1)

    def test_chatgpt_signin_status_models_are_local_operator_only(self):
        from intelligence import chatgpt_account as account
        base = "/api/v1/intelligence/chatgpt/"
        headers = {"X-Operator-Token": "a" * 64, "Origin": "http://127.0.0.1:8002"}
        profile = "c" * 32
        state = {"active": profile, "profiles": [{"profile_id": profile,
                 "email": "fixture@example.invalid", "connected": True, "sharing": True}]}
        self.assertEqual(self.client.get(base + "status").status_code, 403)
        with patch.object(account, "sign_in", return_value=state) as signin:
            self.assertEqual(self.client.post(base + "sign-in", headers=headers,
                                             json={"profile": None}).json(), state)
            signin.assert_called_once()
        with patch.object(account, "list_models", return_value=[
                {"slug": "fixture-model", "display_name": "Fixture"}]) as models:
            self.assertEqual(self.client.post(base + "models", headers=headers,
                                             json={"profile": profile}).json()["models"][0]["slug"],
                             "fixture-model")
            self.assertEqual(models.call_args.args[1], profile)

    def test_gpt_report_readback_requires_operator(self):
        from intelligence.gpt_analysis import get_analysis_dataset, save_gpt_analysis
        now = datetime.now(timezone.utc)
        with closing(sqlite3.connect(self.db)) as conn:
            import_manual(conn, [dict(product_id="gpt-fixture", name="fixture", price="100",
                                      source_url="https://example.invalid/x?token=secret",
                                      evidence_id="ev", observed_at=now.isoformat(),
                                      sales_period="unknown", sales=None)], now=now, attested=True)
            packet = get_analysis_dataset(conn, analysis_type="pricing", now=now)
            saved = save_gpt_analysis(conn, request_id="fixture", analysis_type="pricing",
                                      dataset_fingerprint=packet["dataset_fingerprint"], now=now,
                                      result={"schema_version": 1, "summary": "<script>test</script>",
                                              "assumptions": [], "risks": ["sample only"],
                                              "items": [{"product_id": "gpt-fixture", "evidence_ids": ["ev"],
                                                         "rank": None, "reason": "sample",
                                                         "recommendation": "review", "calculations": []}]})
        path = "/api/v1/intelligence/gpt/analyses"
        headers = {"X-Operator-Token": "a" * 64}
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.get(path, headers=dict(headers, Origin="http://evil.invalid")).status_code, 403)
        response = self.client.get(path, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["data"][0]["analysis_id"], saved["analysis_id"])
        report = self.client.get(path + "/" + saved["analysis_id"], headers=headers)
        self.assertEqual(report.json(), saved)
        self.assertNotIn("token=secret", report.text)
        self.assertEqual(self.client.get(path + "/missing", headers=headers).status_code, 404)
        self.assertEqual(self.client.post(path, headers=headers, json={}).status_code, 503)

    def test_loopback_host_guard_rejects_dns_rebinding_hosts(self):
        for path in ("/ui", "/api/v1/intelligence/snapshots", "/api/v1/intelligence/rank?cohort=test"):
            with self.subTest(path=path):
                response = self.client.get(path, headers={"Host": "attacker.example"})
                self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/api/v1/intelligence/operator/import/snapshots",
            headers={"Host": "attacker.example", "Origin": "http://attacker.example"},
            json={},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.get("/api/v1/intelligence/snapshots",
                            headers={"Host": "LOCALHOST:8002"}).status_code,
            200,
        )

    def test_remote_peer_cannot_spoof_loopback_host(self):
        remote = TestClient(
            self.module.app,
            base_url="http://127.0.0.1:8002",
            client=("192.0.2.10", 45000),
        )
        try:
            for path in ("/", "/ui", "/docs", "/api/license/status",
                         "/api/v1/intelligence/snapshots",
                         "/api/v1/intelligence/rank?cohort=test"):
                with self.subTest(path=path):
                    response = remote.get(path, headers={"Host": "127.0.0.1:8002"})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json()["error"], "local_only")
        finally:
            remote.close()

    def test_verified_observation_and_old_data_isolation(self):
        now = datetime.now(timezone.utc)
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE products(name TEXT,category TEXT,price_twd REAL,source_price_cny REAL)")
        conn.execute("INSERT INTO products(name,category,price_twd,source_price_cny) VALUES ('legacy','x',999,0)")
        conn.commit()
        self.module.init_db()
        self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(products)")],
                         ["name", "category", "price_twd", "source_price_cny"])
        import_manual(conn, [dict(product_id="fixture", name="reviewed", price="200",
                            source_url="https://example.invalid/x", evidence_id="fixture",
                            observed_at=now.isoformat(), sales_period="30d", sales=0)],
                      now=now, attested=True)
        result = self.client.get("/api/v1/intelligence/snapshots").json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["data"][0]["monthly_sales"], 0)
        self.assertEqual(result["data"][0]["price"], "200")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM products").fetchone()[0], 1)

    def test_quote_endpoint(self):
        from intelligence.pricing import NUMERIC_FIELDS
        body = dict.fromkeys(NUMERIC_FIELDS, "0")
        body.update(sale_price="100", fx_twd_per_cny="4.5", purchase_price_cny="10",
                    platform_fee_pct="10", target_margin_pct="20",
                    cost_reference="fixture", cost_as_of=datetime.now(timezone.utc).isoformat())
        result = self.client.post("/api/v1/intelligence/quote", json=body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["net_profit"], "45.00")
        self.assertEqual(result.json()["target_price"], "65")
        del body["ad_cost"]
        self.assertEqual(self.client.post("/api/v1/intelligence/quote", json=body).status_code, 422)
        self.assertEqual(self.client.post("/api/v1/profit/calculate", json=body).status_code, 503)

    def test_market_history_endpoints(self):
        self.assertEqual(self.client.get("/api/v1/intelligence/market").json()["status"], "unavailable")
        self.assertEqual(self.client.get("/api/v1/intelligence/history", params={"product_id":"fixture"}).json()["total"], 0)
        self.assertEqual(self.client.get("/api/v1/intelligence/history", params={"product_id":"fixture","days":91}).status_code, 422)
        now = datetime.now(timezone.utc)
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        import_manual(conn, [dict(product_id="fixture", name="reviewed", price="200",
                            source_url="https://example.invalid/x", evidence_id="fixture",
                            observed_at=now.isoformat(), sales_period="unknown", sales=None)],
                      now=now, attested=True)
        self.assertEqual(self.client.get("/api/v1/intelligence/market").json()["sample_count"], 1)
        self.assertEqual(self.client.get("/api/v1/intelligence/history", params={"product_id":"fixture"}).json()["total"], 1)
        self.assertEqual(self.client.get("/api/v1/trend/series").status_code, 503)

    def test_ai_settings_persist_without_exposing_api_key(self):
        headers = {"Origin": "http://127.0.0.1:8002", "X-Operator-Token": "a" * 64}
        payload = {"provider": "openai", "model": "gpt-test",
                   "api_key": "sk-test-secret", "clear_api_key": False}
        denied = self.client.put("/api/v1/intelligence/ai/settings", json=payload)
        self.assertEqual(denied.status_code, 403)

        with patch("intelligence.ai_provider._store_secret") as store:
            with patch("intelligence.ai_provider._read_secret", return_value="sk-test-secret"):
                saved = self.client.put("/api/v1/intelligence/ai/settings",
                                        json=payload, headers=headers)
                self.assertEqual(saved.status_code, 200)
                self.assertTrue(saved.json()["api_key_configured"])
                self.assertNotIn("sk-test-secret", saved.text)
                store.assert_called_once()
                current = self.client.get("/api/v1/intelligence/ai/settings")
                self.assertEqual(current.status_code, 200)
                self.assertEqual(current.json()["provider"], "openai")
                self.assertEqual(current.json()["model"], "gpt-test")
                self.assertNotIn("api_key", current.json())

        with closing(sqlite3.connect(self.db)) as conn:
            stored = conn.execute(
                "SELECT provider, model, endpoint FROM intelligence_ai_settings"
            ).fetchone()
        self.assertEqual(stored[:2], ("openai", "gpt-test"))
        self.assertNotIn("sk-test-secret", repr(stored))

        with patch.object(self.module, "test_provider_connection",
                          return_value={"status": "available", "provider": "openai",
                                        "model": "gpt-test"}):
            tested = self.client.post("/api/v1/intelligence/ai/test",
                                      json={}, headers=headers)
        self.assertEqual(tested.status_code, 200)
        self.assertEqual(tested.json()["status"], "available")

    def test_rank_and_ai_endpoints(self):
        r = self.client.get("/api/v1/intelligence/rank", params={"cohort":"test"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["total"], 0)
        headers = {"Origin": "http://127.0.0.1:8002", "X-Operator-Token": "a" * 64}
        with patch.dict(os.environ, {"SHOPEE_LMSTUDIO_MODEL": ""}):
            r = self.client.post("/api/v1/intelligence/explain", params={"cohort":"test"},
                                 json={}, headers=headers)
        self.assertEqual(r.json()["reason"], "model_not_configured")
        self.assertEqual(self.client.post("/api/v1/intelligence/profiles", json={}).status_code, 503)


if __name__ == "__main__":
    unittest.main()
