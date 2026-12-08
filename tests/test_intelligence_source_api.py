"""Authenticated FastAPI tests for local provider and source management."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError


from fastapi.testclient import TestClient

from intelligence import provider_registry


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "selekt" / "selekt-frontend"
TOKEN = "a" * 64
ORIGIN = "http://127.0.0.1:8002"


class SourceManagementAPITests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "source-api.db"
        env = patch.dict(os.environ, {
            "SELEKT_DB_PATH": str(self.db),
            "SELEKT_LICENSE_SECRET": "",
            "SHOPEE_OPERATOR_TOKEN": TOKEN,
            "SHOPEE_FEED_ALLOWED_HOSTS": "",
        })
        env.start()
        self.addCleanup(env.stop)
        sys.path.insert(0, str(FRONTEND))
        self.addCleanup(lambda: sys.path.remove(str(FRONTEND)))
        spec = importlib.util.spec_from_file_location(
            "intelligence_source_api_fixture", FRONTEND / "main.py"
        )
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.client = TestClient(
            self.module.app,
            base_url=ORIGIN,
            client=("127.0.0.1", 8002),
        )
        self.headers = {
            "Origin": ORIGIN,
            "X-Operator-Token": TOKEN,
        }
        self.vault = {}
        self.store_patch = patch.object(
            provider_registry,
            "_store_credentials",
            side_effect=lambda source_id, value: self.vault.__setitem__(
                source_id, dict(value)
            ),
        )
        self.load_patch = patch.object(
            provider_registry,
            "_load_credentials",
            side_effect=lambda source_id: dict(self.vault.get(source_id, {})),
        )
        self.delete_patch = patch.object(
            provider_registry,
            "_delete_credentials",
            side_effect=lambda source_id: self.vault.pop(source_id, None),
        )
        for item in (self.store_patch, self.load_patch, self.delete_patch):
            item.start()
            self.addCleanup(item.stop)

    def create_source(self, **changes):
        payload = {
            "provider_key": "authorized_json_feed",
            "name": "Authorized fixture feed",
            "endpoint": "https://feed.example.com/v1/products",
            "market": "tw",
            "authorization_reference": "permission-record-2026-12",
            "attested": True,
            "interval_minutes": 60,
            "enabled": True,
            "credentials": {"bearer_token": "source-secret-token"},
        }
        payload.update(changes)
        return self.client.post(
            "/api/v1/intelligence/sources",
            json=payload,
            headers=self.headers,
        )

    def nex_fixture(self):
        from intelligence.nexscope import ENDPOINT
        response = self.create_source(provider_key="nexscope", endpoint=ENDPOINT,
                                      credentials={"api_key": "private-nex-key", "keyword": "coffee"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("private-nex-key", response.text)
        sid = response.json()["source_id"]
        stamp = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        product = dict(shopId="123", pid="456", title="fixture",
                       productUrl="https://shopee.tw/product/123/456?tracking=1",
                       currency="TWD", price=101, minPrice=101, maxPrice=101,
                       skuNumber=1, status=1, notExist=0, lastModiTime=stamp,
                       statTime=stamp, sold=20, estimateSold=999, historicalSold=5000)
        return sid, "/api/v1/intelligence/sources/" + sid, dict(
            code=0, data=dict(sourceType="shopee", products=[product], costToken=3))

    def test_nexscope_paid_consent_and_review_boundary(self):
        sid, url, data = self.nex_fixture()
        with patch("intelligence.nexscope.fetch_search", return_value=data) as fetch:
            self.assertEqual(self.client.post(url+"/refresh", headers=self.headers).status_code, 403)
            fetch.assert_not_called()
            for expected in (1, 0):
                response = self.client.post(url+"/refresh", headers=self.headers,
                                            json={"approve_one_paid_call": True})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["review"]["staged"], expected)
            self.assertEqual(fetch.call_count, 2)
        with self.module.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intelligence_snapshots").fetchone()[0], 0)
            self.assertNotIn("private-nex-key", " ".join(conn.iterdump()))
        path = url + "/candidates"
        rows = self.client.get(path, headers=self.headers).json()["data"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sales"], 20)
        body = dict(evidence_id=rows[0]["evidence_id"], decision="approve")
        self.assertNotEqual(self.client.post(path, json=body).status_code, 200)
        self.assertEqual(self.client.post(path, headers=self.headers, json=dict(body, price=1)).status_code, 422)
        result = self.client.post(path, headers=self.headers, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["inserted"], 1)
        self.assertEqual(self.client.post(path, headers=self.headers, json=body).status_code, 409)
        with self.module.get_conn() as conn:
            import json
            row = json.loads(conn.execute("SELECT payload FROM intelligence_snapshots").fetchone()[0])
            self.assertEqual(row["source_kind"], "licensed_provider")
            self.assertEqual(row["price"], "101")
            self.assertEqual(row["sales"], 20)

    def test_nexscope_expired_approval_and_rejection(self):
        sid, url, data = self.nex_fixture()
        with patch("intelligence.nexscope.fetch_search", return_value=data):
            self.module._refresh_source(sid, paid_approved=True)
        path = url + "/candidates"
        eid = self.client.get(path, headers=self.headers).json()["data"][0]["evidence_id"]
        with patch("intelligence.nexscope_review.datetime") as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(days=2)
            result = self.client.post(path, headers=self.headers, json=dict(evidence_id=eid, decision="approve"))
            self.assertEqual(result.status_code, 409)
        result = self.client.post(path, headers=self.headers, json=dict(evidence_id=eid, decision="reject"))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.get(path, headers=self.headers).json()["data"], [])
        with self.module.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intelligence_snapshots").fetchone()[0], 0)

    def test_nexscope_budget_survives_restart_and_limits_failures(self):
        sid, url, data = self.nex_fixture()
        path = url + "/schedule"
        for count in (None, True, 0, 31):
            response = self.client.patch(path, headers=self.headers, json=dict(enabled=True, paid_calls=count))
            self.assertEqual(response.status_code, 422)
        body = dict(enabled=True, paid_calls=2)
        self.assertEqual(self.client.patch(path, headers=self.headers, json=body).status_code, 200)
        self.assertEqual(self.client.patch(path, headers=self.headers, json=body).status_code, 409)
        self.module.init_db()
        with patch("intelligence.nexscope.fetch_search", side_effect=[
                HTTPError("https://example.org", 429, "busy", {}, None), data]) as fetch:
            self.schedule_state(sid, overdue=True)
            with self.assertRaises(self.module.HTTPException):
                self.module._refresh_source(sid, scheduled=True)
            self.assertEqual(self.schedule_state(sid)[1], 0)
            self.schedule_state(sid, overdue=True)
            self.module._refresh_source(sid, scheduled=True)
            self.assertIsNone(self.schedule_state(sid))
            self.module._refresh_source(sid, scheduled=True)
            self.assertEqual(fetch.call_count, 2)

    def test_nexscope_pause_clears_budget(self):
        sid, url, _ = self.nex_fixture()
        for options in (dict(enabled=True, paid_calls=2), dict(enabled=False)):
            result = self.client.patch(url+"/schedule", headers=self.headers, json=options)
            self.assertEqual(result.status_code, 200)
        with self.module.get_conn() as conn:
            self.assertIsNone(conn.execute("SELECT remaining FROM nexscope_budget WHERE source_id=?", (sid,)).fetchone())

    def test_operator_auth_required_for_source_api(self):
        self.assertEqual(
            self.client.get("/api/v1/intelligence/sources").status_code, 403
        )
        originless_read = self.client.get(
            "/api/v1/intelligence/sources",
            headers={"X-Operator-Token": TOKEN},
        )
        self.assertEqual(originless_read.status_code, 200)
        bad_origin = dict(self.headers, Origin="http://attacker.example")
        self.assertEqual(
            self.client.get(
                "/api/v1/intelligence/sources", headers=bad_origin
            ).status_code,
            403,
        )
        remote = TestClient(
            self.module.app,
            base_url=ORIGIN,
            client=("192.0.2.10", 45000),
        )
        try:
            response = remote.get(
                "/api/v1/intelligence/sources", headers=self.headers
            )
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["error"], "local_only")
        finally:
            remote.close()

    def test_provider_and_source_listing_never_expose_credentials(self):
        providers = self.client.get(
            "/api/v1/intelligence/providers", headers=self.headers
        )
        self.assertEqual(providers.status_code, 200)
        self.assertIn(
            "shopee_open_platform",
            {item["key"] for item in providers.json()["data"]},
        )
        self.assertEqual(next(
            item for item in providers.json()["data"]
            if item["key"] == "shopee_open_platform"
        )["ready"], provider_registry.SHOPEE_ENABLED)

        created = self.create_source()
        self.assertEqual(created.status_code, 200)
        source = created.json()
        self.assertTrue(source["credentials_configured"])
        self.assertNotIn("credentials", source)
        self.assertNotIn("bearer_token", source)
        self.assertNotIn("source-secret-token", created.text)

        listed = self.client.get(
            "/api/v1/intelligence/sources", headers=self.headers
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["total"], 1)
        self.assertNotIn("source-secret-token", listed.text)
        fetched = self.client.get(
            "/api/v1/intelligence/sources/" + source["source_id"],
            headers=self.headers,
        )
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["source_id"], source["source_id"])

    def test_create_rejects_pending_provider_and_unattested_source(self):
        pending = self.create_source(provider_key="shopee_open_platform")
        self.assertEqual(pending.status_code, 422 if provider_registry.SHOPEE_ENABLED else 501)
        self.assertEqual(self.create_source(provider_key="third_party_market_api").status_code, 501)
        unattested = self.create_source(attested=False)
        self.assertEqual(unattested.status_code, 422)

    def test_enable_disable_and_delete_manage_os_credentials(self):
        created = self.create_source()
        self.assertEqual(created.status_code, 200)
        source_id = created.json()["source_id"]
        self.assertIn(source_id, self.vault)

        disabled = self.client.patch(
            f"/api/v1/intelligence/sources/{source_id}/enabled",
            json={"enabled": False},
            headers=self.headers,
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json()["enabled"])

        invalid = self.client.patch(
            f"/api/v1/intelligence/sources/{source_id}/enabled",
            json={"enabled": 1},
            headers=self.headers,
        )
        self.assertEqual(invalid.status_code, 422)

        enabled = self.client.patch(
            f"/api/v1/intelligence/sources/{source_id}/enabled",
            json={"enabled": True},
            headers=self.headers,
        )
        self.assertEqual(enabled.status_code, 200)
        self.assertTrue(enabled.json()["enabled"])

        deleted = self.client.delete(
            f"/api/v1/intelligence/sources/{source_id}",
            headers=self.headers,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["deleted"])
        self.assertNotIn(source_id, self.vault)
        self.assertEqual(
            self.client.get(
                f"/api/v1/intelligence/sources/{source_id}",
                headers=self.headers,
            ).status_code,
            404,
        )

    def feed(self):
        return {"schema_version": 1, "rows": [{
            "product_id": "lease-item", "name": "Fixture", "price": "199",
            "source_url": "https://shop.example.com/products/1",
            "evidence_id": "fixture-lease", "market": "tw", "currency": "TWD",
            "observed_at": (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(),
            "sales_period": "unknown", "sales": None,
        }]}

    def test_overlapping_refresh_calls_transport_once_and_allows_other_source(self):
        sid = self.create_source().json()["source_id"]
        url = f"/api/v1/intelligence/sources/{sid}/refresh"
        entered, release = Event(), Event()

        def fetch(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise TimeoutError()
            return self.feed()

        with patch("intelligence.provider_adapter.fetch_feed", side_effect=fetch) as transport:
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(self.client.post, url, headers=self.headers)
                try:
                    self.assertTrue(entered.wait(5))
                    second = self.client.post(url, headers=self.headers)
                    self.assertEqual(second.status_code, 409, second.text)
                    with self.module.get_conn() as conn:
                        self.module.start_source_run(conn, "other", "authorized_json_feed")
                finally:
                    release.set()
                result = first.result(timeout=5)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["run"]["inserted"], 1)
            transport.assert_called_once()

    def test_reclaimed_worker_cannot_write_or_finish_replacement(self):
        sid = self.create_source().json()["source_id"]
        url = f"/api/v1/intelligence/sources/{sid}/refresh"

        def reclaim(*args, **kwargs):
            with self.module.get_conn() as conn:
                conn.execute("UPDATE intelligence_data_source_runs SET started_at=?",
                             ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),))
                self.module.start_source_run(conn, sid, "authorized_json_feed")
            return self.feed()

        with patch("intelligence.provider_adapter.fetch_feed", side_effect=reclaim):
            response = self.client.post(url, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.text)
        with self.module.get_conn() as conn:
            runs = self.module.list_source_runs(conn, sid)
            self.assertEqual([r["status"] for r in runs], ["running", "failed"])
            self.assertEqual(runs[1]["error_code"], "source_run_expired")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intelligence_snapshots").fetchone()[0], 0)

    def test_success_receipt_failure_rolls_back_snapshot(self):
        sid = self.create_source().json()["source_id"]
        original = self.module.finish_source_run

        def finish(*args, **kwargs):
            if kwargs["status"] == "success":
                raise ValueError("simulated failure")
            return original(*args, **kwargs)

        with patch("intelligence.provider_adapter.fetch_feed", return_value=self.feed()), \
                patch.object(self.module, "finish_source_run", side_effect=finish):
            response = self.client.post(f"/api/v1/intelligence/sources/{sid}/refresh",
                                        headers=self.headers)
        self.assertEqual(response.status_code, 502)
        with self.module.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM intelligence_snapshots").fetchone()[0], 0)
            self.assertEqual(self.module.list_source_runs(conn, sid)[0]["status"], "failed")

    def schedule_fixture(self):
        sid = self.create_source().json()["source_id"]
        url = f"/api/v1/intelligence/sources/{sid}/schedule"
        self.assertIsNone(self.schedule_state(sid))
        response = self.client.patch(url, headers=self.headers, json={"enabled": True})
        self.assertEqual(response.status_code, 200, response.text)
        return sid, url

    def schedule_state(self, sid, *, overdue=False):
        with self.module.get_conn() as conn:
            if overdue:
                conn.execute("UPDATE intelligence_source_schedule SET due=1 WHERE source_id=?", (sid,))
            return conn.execute("SELECT due,retries FROM intelligence_source_schedule WHERE source_id=?",
                                (sid,)).fetchone()

    def test_lifespan_starts_worker_and_stops_cleanly(self):
        sid, _ = self.schedule_fixture()
        self.schedule_state(sid, overdue=True)
        called = Event()

        def fetch(*args, **kwargs):
            called.set()
            return self.feed()

        with patch("intelligence.provider_adapter.fetch_feed", side_effect=fetch) as transport:
            with TestClient(self.module.app):
                self.assertTrue(called.wait(5))
            transport.assert_called_once()
        with self.module.get_conn() as conn:
            self.assertEqual(self.module.list_source_runs(conn, sid)[0]["status"], "success")

    def test_schedule_opt_in_pause_and_disable(self):
        sid, url = self.schedule_fixture()
        self.assertGreater(self.schedule_state(sid)[0], datetime.now(timezone.utc).timestamp())
        self.assertEqual(self.client.patch(url, headers=self.headers, json={"enabled": 1}).status_code, 422)
        self.assertNotEqual(self.client.patch(url, json={"enabled": False}).status_code, 200)
        self.client.patch(url, headers=self.headers, json={"enabled": False})
        self.assertIsNone(self.schedule_state(sid))
        with patch("intelligence.provider_adapter.fetch_feed", return_value=self.feed()) as fetch:
            self.module._refresh_source(sid, scheduled=True)
            fetch.assert_not_called()
            self.module._refresh_source(sid)
            fetch.assert_called_once()
        self.client.patch(url, headers=self.headers, json={"enabled": True})
        self.client.patch(url.replace("/schedule", "/enabled"), headers=self.headers, json={"enabled": False})
        self.assertIsNone(self.schedule_state(sid))

    def test_restart_coalesces_overdue_and_honors_license(self):
        sid, _ = self.schedule_fixture()
        self.schedule_state(sid, overdue=True)
        self.module.init_db()
        with patch("intelligence.provider_adapter.fetch_feed", return_value=self.feed()) as fetch:
            for allowed in (False, True, True):
                stop = Event()
                with patch.object(stop, "wait", side_effect=lambda seconds: stop.set()):
                    self.module.source_scheduler.poll(self.module.get_conn, self.module._refresh_source,
                                                      lambda: allowed, stop)
                self.assertEqual(fetch.call_count, int(allowed))
        self.assertEqual(self.schedule_state(sid)[1], 0)
        with self.module.get_conn() as conn:
            self.assertEqual(self.module.list_source_runs(conn, sid)[0]["status"], "success")

    def test_schedule_retry_after_cap_and_ambiguous_failure(self):
        sid, _ = self.schedule_fixture()
        limited = HTTPError("https://example.org", 429, "limited", {"Retry-After": "100"}, None)
        unavailable = HTTPError("https://example.org", 503, "busy", {}, None)
        for failure, count, minimum in [(limited, 1, 100), (unavailable, 2, 120),
                                        (unavailable, 3, 240), (unavailable, 0, 3599),
                                        (TimeoutError(), 0, 3599), (ValueError(), 0, 3599)]:
            self.schedule_state(sid, overdue=True)
            before = int(datetime.now(timezone.utc).timestamp())
            with patch("intelligence.provider_adapter.fetch_feed", side_effect=failure):
                with self.assertRaises(self.module.HTTPException):
                    self.module._refresh_source(sid, scheduled=True)
            due, retries = self.schedule_state(sid)
            self.assertEqual(retries, count)
            self.assertGreaterEqual(due - before, minimum)

    def test_manual_refresh_records_success_and_counts(self):
        created = self.create_source()
        source_id = created.json()["source_id"]
        with patch.object(
            self.module,
            "refresh_data_source",
            return_value={
                "source_id": source_id,
                "provider_key": "authorized_json_feed",
                "inserted": 3,
                "unchanged": 2,
            },
        ) as refresh:
            response = self.client.post(
                f"/api/v1/intelligence/sources/{source_id}/refresh",
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 200, response.text)
        refresh.assert_called_once()
        run = response.json()["run"]
        self.assertEqual(run["status"], "success")
        self.assertEqual((run["inserted"], run["unchanged"]), (3, 2))
        self.assertIsNone(run["error_code"])

        history = self.client.get(
            f"/api/v1/intelligence/sources/{source_id}/runs",
            headers=self.headers,
        )
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json()["total"], 1)
        self.assertEqual(history.json()["data"][0]["run_id"], run["run_id"])

    def test_manual_refresh_failure_is_logged_without_exception_or_secret(self):
        created = self.create_source()
        source_id = created.json()["source_id"]
        with patch.object(
            self.module,
            "refresh_data_source",
            side_effect=ValueError("source-secret-token must never be logged"),
        ):
            response = self.client.post(
                f"/api/v1/intelligence/sources/{source_id}/refresh",
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 502)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "feed_contract_rejected")
        self.assertNotIn("source-secret-token", response.text)

        history = self.client.get(
            f"/api/v1/intelligence/sources/{source_id}/runs",
            headers=self.headers,
        )
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json()["total"], 1)
        run = history.json()["data"][0]
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["error_code"], "feed_contract_rejected")
        self.assertNotIn("source-secret-token", history.text)
        self.assertNotIn("must never be logged", history.text)

    def test_disabled_source_does_not_start_refresh_or_call_adapter(self):
        created = self.create_source(enabled=False)
        source_id = created.json()["source_id"]
        with patch.object(self.module, "refresh_data_source") as refresh:
            response = self.client.post(
                f"/api/v1/intelligence/sources/{source_id}/refresh",
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 409)
        refresh.assert_not_called()
        history = self.client.get(
            f"/api/v1/intelligence/sources/{source_id}/runs",
            headers=self.headers,
        )
        self.assertEqual(history.json()["total"], 0)

    def test_missing_source_and_invalid_run_limit_are_rejected(self):
        missing = "0" * 32
        self.assertEqual(
            self.client.get(
                f"/api/v1/intelligence/sources/{missing}",
                headers=self.headers,
            ).status_code,
            404,
        )
        created = self.create_source(credentials={})
        source_id = created.json()["source_id"]
        self.assertEqual(
            self.client.get(
                f"/api/v1/intelligence/sources/{source_id}/runs?limit=101",
                headers=self.headers,
            ).status_code,
            422,
        )


if __name__ == "__main__":
    unittest.main()
