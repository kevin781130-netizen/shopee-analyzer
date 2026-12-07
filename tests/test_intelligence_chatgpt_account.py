"""Offline contract tests; no real sign-in, token usage, or network requests."""
import io
import json
import unittest
from urllib.parse import urlsplit, parse_qs
from unittest.mock import patch

from intelligence import chatgpt_account as account


class ChatGPTAccountTests(unittest.TestCase):
    def test_license_loader_independent_of_mcp(self):
        import os
        import subprocess
        import sys
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        script = (
            "import sys; sys.modules['mcp'] = None; "
            "from intelligence.license_bridge import load_license_check; "
            "from intelligence.chatgpt_account import analyze; "
            "assert load_license_check()()"
        )
        env = dict(os.environ, SELEKT_LICENSE_SECRET="")
        result = subprocess.run([sys.executable, "-c", script], cwd=root,
                                env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_authorize_contract(self):
        url = account.authorization_url(host_id="urn:uuid:fixture",
            client_id="dynamic_agent_client", redirect_uri="http://127.0.0.1:1234/auth/callback",
            state="state", nonce="nonce", verifier="verifier")
        q = parse_qs(urlsplit(url).query)
        self.assertEqual(urlsplit(url).netloc, "auth.openai.com")
        self.assertEqual(q["client_id"], ["dynamic_agent_client"])
        self.assertEqual(q["agent_name_hint"], ["Shopee Analyzer"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertIn("chatgpt.tokens.use.direct", q["scope"][0])
        self.assertEqual(q["resource"], ["https://api.openai.com/v1"])

    def test_callback_rejects_state_and_client_mismatch(self):
        self.assertEqual(account.parse_callback("/auth/callback?state=s&code=c&client_id=issued",
            state="s", client_id="dynamic_agent_client"), ("c", "issued"))
        for path in ("/auth/callback?state=x&code=c&client_id=issued",
                     "/auth/callback?state=s&code=c&client_id=other",
                     "/auth/callback?state=s&state=s&code=c"):
            with self.assertRaises(account.AccountError):
                account.parse_callback(path, state="s", client_id="issued")

    def test_denied_callback_never_exchanges_code(self):
        with self.assertRaisesRegex(account.AccountError, "authorization_denied"):
            account.parse_callback("/auth/callback?state=s&error=access_denied",
                                   state="s", client_id="dynamic_agent_client")

    def test_status_does_not_expose_secrets(self):
        status = account.public_status({"active": "p", "profiles": {"p": {
            "identity": {"email": "test@example.invalid"}, "access_token": "secret",
            "refresh_token": "secret", "id_token": "secret", "scopes": list(account.USAGE_SCOPES)}}})
        self.assertTrue(status["profiles"][0]["sharing"])
        self.assertNotIn("secret", repr(status))

    def test_stream_requires_completed(self):
        def sse(*events):
            return io.BytesIO("".join("data: "+json.dumps(event)+"\n\n" for event in events).encode())
        delta = {"type": "response.output_text.delta", "delta": "{}"}
        self.assertEqual(account._completed_text(sse(delta, {"type": "response.completed"})), "{}")
        with self.assertRaisesRegex(account.AccountError, "inference_not_completed"):
            account._completed_text(sse(delta))
        with self.assertRaisesRegex(account.AccountError, "empty_inference"):
            account._completed_text(sse({"type": "response.completed"}))
        with self.assertRaisesRegex(account.AccountError, "subscription_sharing_usage_unavailable"):
            account._completed_text(sse({"type": "error", "code": "subscription_sharing_usage_unavailable"}))
        with self.assertRaisesRegex(account.AccountError, "subscription_sharing_usage_limit_exceeded"):
            account._completed_text(sse({"type": "response.failed", "response": {
                "error": {"code": "subscription_sharing_usage_limit_exceeded"}}}))

    @patch.object(account, "_active_token", return_value="fixture")
    @patch.object(account, "_json_request")
    def test_catalog_uses_only_visible_account_models(self, request, _token):
        request.return_value = {"models": [{"slug": "shown", "display_name": "Shown", "visibility": "list"},
                                          {"slug": "hidden", "display_name": "Hidden", "visibility": "hide"}]}
        self.assertEqual(account.list_models(None), [{"slug": "shown", "display_name": "Shown"}])
        request.assert_called_once_with("https://api.openai.com/v1/models", token="fixture")

    def test_grant_does_not_invent_missing_scope(self):
        credentials = account._credentials({"token_type": "Bearer", "access_token": "a",
            "refresh_token": "r", "expires_in": 3600, "scope": "openid"})
        self.assertFalse(account.USAGE_SCOPES <= set(credentials["scopes"]))


if __name__ == "__main__":
    unittest.main()
