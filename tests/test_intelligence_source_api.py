"""Authenticated FastAPI tests for local provider and source management."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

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
        self.assertFalse(next(
            item for item in providers.json()["data"]
            if item["key"] == "shopee_open_platform"
        )["ready"])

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
        self.assertEqual(pending.status_code, 501)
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
