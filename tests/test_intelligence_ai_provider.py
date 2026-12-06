"""Unit tests for provider routing, secret isolation and endpoint validation."""
import sqlite3
import unittest
from unittest.mock import patch

from intelligence import ai_provider


class AIProviderTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        ai_provider.init_ai_settings(self.conn)
        self.addCleanup(self.conn.close)

    def test_default_and_local_settings_persist(self):
        default = ai_provider.get_ai_settings(self.conn)
        self.assertEqual(default["provider"], "lm_studio")
        self.assertFalse(default["api_key_required"])
        saved = ai_provider.save_ai_settings(
            self.conn, {"provider": "lm_studio", "model": "qwen-local"}
        )
        self.assertEqual(saved["model"], "qwen-local")
        self.assertEqual(saved["provider"], "lm_studio")
        columns = {row[1] for row in self.conn.execute(
            "PRAGMA table_info(intelligence_ai_settings)"
        )}
        self.assertEqual(columns, {"singleton", "provider", "model", "endpoint", "updated_at"})

    def test_cloud_key_is_os_stored_and_not_written_to_sqlite(self):
        payload = {"provider": "openai", "model": "gpt-fixture", "api_key": "sk-secret-fixture"}
        with patch.object(ai_provider, "_store_secret") as store:
            with patch.object(ai_provider, "_read_secret", return_value="sk-secret-fixture"):
                saved = ai_provider.save_ai_settings(self.conn, payload)
        store.assert_called_once()
        self.assertTrue(saved["api_key_configured"])
        row = self.conn.execute(
            "SELECT provider, model, endpoint FROM intelligence_ai_settings"
        ).fetchone()
        self.assertNotIn("sk-secret-fixture", repr(tuple(row)))
        self.assertNotIn("api_key", saved)

    def test_custom_endpoint_requires_https_except_loopback(self):
        for endpoint in (
            "http://api.example.com/v1",
            "https://user:pass@example.com/v1",
            "https://api.example.com/v1?token=secret",
            "https://api.example.com/v1#fragment",
            "https://*.example.com/v1",
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(ai_provider.AISettingsError):
                ai_provider._validate_custom_endpoint(endpoint)
        self.assertEqual(
            ai_provider._validate_custom_endpoint("http://127.0.0.1:1234/v1"),
            "http://127.0.0.1:1234/v1",
        )
        self.assertEqual(
            ai_provider._validate_custom_endpoint("https://api.example.com/v1/"),
            "https://api.example.com/v1",
        )

    def test_private_dns_resolution_is_rejected_for_remote_providers(self):
        record = (2, 1, 6, "", ("127.0.0.1", 443))
        with patch.object(ai_provider.socket, "getaddrinfo", return_value=[record]):
            with self.assertRaisesRegex(ai_provider.AISettingsError, "endpoint_address_not_allowed"):
                ai_provider._resolve_address("api.example.com", 443)

    def test_openai_adapter_uses_authorization_header(self):
        settings = {"provider": "openai", "model": "gpt-fixture", "endpoint": ""}
        messages = [{"role": "user", "content": "hello"}]
        result = {"choices": [{"message": {"content": "OK"}}]}
        with patch.object(ai_provider, "_post_json", return_value=result) as post:
            self.assertEqual(ai_provider._call_provider(settings, "sk-test", messages), "OK")
        url, payload, headers = post.call_args.args[:3]
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer sk-test")
        self.assertEqual(payload["model"], "gpt-fixture")
        self.assertFalse(payload["stream"])

    def test_lm_studio_and_openai_compatible_adapters(self):
        messages = [{"role": "user", "content": "hello"}]
        result = {"choices": [{"message": {"content": "OK"}}]}
        local = {"provider": "lm_studio", "model": "qwen-local", "endpoint": ""}
        with patch.object(ai_provider, "_post_json", return_value=result) as post:
            self.assertEqual(ai_provider._call_provider(local, "", messages), "OK")
        self.assertEqual(
            post.call_args.args[0],
            "http://127.0.0.1:1234/v1/chat/completions",
        )
        self.assertTrue(post.call_args.kwargs["allow_loopback_http"])
        self.assertNotIn("Authorization", post.call_args.args[2])

        compatible = {
            "provider": "openai_compatible",
            "model": "local-compatible",
            "endpoint": "http://127.0.0.1:1234/v1",
        }
        with patch.object(ai_provider, "_post_json", return_value=result) as post:
            self.assertEqual(
                ai_provider._call_provider(compatible, "compat-key", messages),
                "OK",
            )
        self.assertEqual(
            post.call_args.args[0],
            "http://127.0.0.1:1234/v1/chat/completions",
        )
        self.assertEqual(post.call_args.args[2]["Authorization"], "Bearer compat-key")
        self.assertTrue(post.call_args.kwargs["allow_loopback_http"])

    def test_credential_store_failure_does_not_fall_back_to_sqlite(self):
        payload = {"provider": "openai", "model": "gpt-fixture", "api_key": "sk-never-store"}
        with patch.object(
            ai_provider, "_store_secret",
            side_effect=ai_provider.AISettingsError("os_credential_store_unavailable", 503),
        ):
            with self.assertRaises(ai_provider.AISettingsError):
                ai_provider.save_ai_settings(self.conn, payload)
        count = self.conn.execute(
            "SELECT COUNT(*) FROM intelligence_ai_settings"
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_claude_and_gemini_adapters(self):
        claude = {"provider": "claude", "model": "claude-fixture", "endpoint": ""}
        gemini = {"provider": "gemini", "model": "gemini-fixture", "endpoint": ""}
        messages = [{"role": "system", "content": "system"},
                    {"role": "user", "content": "hello"}]
        with patch.object(ai_provider, "_post_json",
                          return_value={"content": [{"type": "text", "text": "Claude OK"}]}) as post:
            self.assertEqual(ai_provider._call_provider(claude, "claude-key", messages), "Claude OK")
            self.assertEqual(post.call_args.args[2]["x-api-key"], "claude-key")
        with patch.object(ai_provider, "_post_json",
                          return_value={"candidates": [{"content": {"parts": [{"text": "Gemini OK"}]}}]}) as post:
            self.assertEqual(ai_provider._call_provider(gemini, "gemini-key", messages), "Gemini OK")
            self.assertEqual(post.call_args.args[2]["x-goog-api-key"], "gemini-key")

    def test_explain_sends_only_numeric_metrics(self):
        settings = {"provider": "openai", "model": "gpt-fixture", "endpoint": ""}
        metrics = {
            "rank": 1, "score": 90, "monthly_sales": 20, "comparable_count": 5,
            "margin_pct": "25.0", "net_profit": "50", "target_price": "200",
        }
        ranked = {"data": [{**metrics, "name": "private product name",
                            "source_url": "https://private.example/item"}]}
        with patch.object(ai_provider, "get_api_key", return_value="sk-test"):
            with patch.object(ai_provider, "_call_provider", return_value="analysis") as call:
                result = ai_provider.explain_rank(ranked, settings)
        self.assertEqual(result["status"], "available")
        prompt = call.call_args.args[2][1]["content"]
        self.assertNotIn("private product name", prompt)
        self.assertNotIn("private.example", prompt)
        self.assertIn('"rank": 1', prompt)

    def test_provider_failure_has_no_automatic_cloud_fallback(self):
        settings = {"provider": "openai", "model": "gpt-fixture", "endpoint": ""}
        metrics = {
            "rank": 1, "score": 90, "monthly_sales": 20, "comparable_count": 5,
            "margin_pct": "25.0", "net_profit": "50", "target_price": "200",
        }
        with patch.object(ai_provider, "get_api_key", return_value="sk-test"):
            with patch.object(ai_provider, "_call_provider",
                              side_effect=ai_provider.AISettingsError(
                                  "provider_unreachable_or_invalid_response", 502)) as call:
                result = ai_provider.explain_rank({"data": [metrics]}, settings)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["reason"], "provider_unreachable_or_invalid_response")
        call.assert_called_once()


if __name__ == "__main__":
    unittest.main()
