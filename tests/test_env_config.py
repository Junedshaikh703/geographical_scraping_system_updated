"""Unit and API tests for .env file configuration, AQ. key support, secret masking, and live reload."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
from fastapi.testclient import TestClient

from app.email_outreach.email_generator import resolve_email_llm
from app.main import app, get_cde_engine
from app.services.env_config import (
    ENV_SPEC_MAP,
    get_env_config_status,
    reload_runtime_environment,
    test_gemini_connection as probe_gemini_connection,
    update_env_config,
)
from app.services.extraction import _extract_with_ai, clear_failed_gemini_keys_cache


class TestEnvConfigAndUI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env_file = Path(self.tmp.name) / ".env"
        self.env_file.write_text(
            "# Header Comment\n"
            "GEMINI_API_KEY=AQ.MockInitialAuthKey12345678\n"
            "GEMINI_MODEL=gemini-3.8-flash\n"
            "CDE_LLM_PROVIDER=none\n"
            "SMTP_HOST=\n"
            "SMTP_PORT=587\n"
            "SMTP_PASSWORD=initial-smtp-secret\n",
            encoding="utf-8",
        )
        # Snapshot keys we touch so tests never leak env state
        self._watched_keys = list(ENV_SPEC_MAP.keys()) + ["DAKINI_ENV_FILE"]
        self._orig_env = {k: os.environ.get(k) for k in self._watched_keys}
        os.environ["DAKINI_ENV_FILE"] = str(self.env_file)
        for k in ("GEMINI_API_KEY", "GEMINI_MODEL", "CDE_LLM_PROVIDER", "SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "EMAIL_FROM_ADDRESS", "EMAIL_OUTREACH_API_KEY"):
            os.environ.pop(k, None)
        reload_runtime_environment(env_path=self.env_file, cde_engine=get_cde_engine())

    def tearDown(self):
        clear_failed_gemini_keys_cache()
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        # Restore runtime back to original workspace .env state
        reload_runtime_environment(cde_engine=get_cde_engine())
        self.tmp.cleanup()

    def test_get_env_config_never_exposes_plaintext_secrets(self):
        client = TestClient(app)
        resp = client.get("/api/settings/env")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        raw_text = resp.text

        self.assertTrue(body["gemini_configured"])
        self.assertEqual(body["gemini_key_format"], "Google Auth Key (AQ.)")
        self.assertEqual(body["fields"]["GEMINI_API_KEY"]["masked_preview"], "••••••••5678")
        self.assertNotIn("AQ.MockInitialAuthKey12345678", raw_text)
        self.assertNotIn("initial-smtp-secret", raw_text)

    def test_settings_endpoints_enforce_api_key_when_configured(self):
        os.environ["EMAIL_OUTREACH_API_KEY"] = "secret-admin-token"
        client = TestClient(app)

        self.assertEqual(client.get("/api/settings/env").status_code, 401)
        self.assertEqual(client.put("/api/settings/env", json={"updates": {"GEMINI_MODEL": "gemini-3.8-flash"}}).status_code, 401)
        self.assertEqual(client.post("/api/settings/test-gemini", json={}).status_code, 401)
        self.assertEqual(client.post("/api/settings/reload").status_code, 401)

        ok = client.get("/api/settings/env", headers={"X-Outreach-API-Key": "secret-admin-token"})
        self.assertEqual(ok.status_code, 200)
        self.assertNotIn("secret-admin-token", ok.text)

    def test_validation_blocks_unknown_keys_and_control_characters(self):
        client = TestClient(app)
        bad_key = client.put("/api/settings/env", json={"updates": {"ARBITRARY_ENV_VAR": "x"}})
        self.assertEqual(bad_key.status_code, 422)

        bad_newline = client.put("/api/settings/env", json={"updates": {"SMTP_HOST": "smtp.gmail.com\nEVIL=1"}})
        self.assertEqual(bad_newline.status_code, 422)

    def test_update_preserves_comments_blank_secrets_and_supports_clear_keys(self):
        status = update_env_config(
            {
                "GEMINI_API_KEY": "",  # blank secret input must NOT wipe existing key
                "SMTP_HOST": "smtp.gmail.com",
                "SMTP_PORT": "587",
                "SMTP_USERNAME": "sender@example.com",
                "EMAIL_FROM_ADDRESS": "sender@example.com",
            },
            clear_keys=["SMTP_PASSWORD"],
            env_path=self.env_file,
            cde_engine=get_cde_engine(),
        )
        self.assertTrue(status["gemini_configured"])
        self.assertFalse(status["fields"]["SMTP_PASSWORD"]["configured"])
        file_text = self.env_file.read_text(encoding="utf-8")
        self.assertIn("# Header Comment", file_text)
        self.assertIn("GEMINI_API_KEY=AQ.MockInitialAuthKey12345678", file_text)
        self.assertIn("SMTP_HOST=smtp.gmail.com", file_text)
        self.assertIn("SMTP_PASSWORD=\n", file_text)

    def test_put_env_hot_reloads_cde_email_and_scraper_runtime(self):
        client = TestClient(app)
        resp = client.put(
            "/api/settings/env",
            json={
                "updates": {
                    "GEMINI_API_KEY": "AQ.MockHotReloadedKey998877",
                    "GEMINI_MODEL": "gemini-3.5-flash-lite",
                    "CDE_LLM_PROVIDER": "gemini",
                    "EMAIL_LLM_PROVIDER": "auto",
                    "SMTP_HOST": "smtp.gmail.com",
                    "SMTP_PORT": "587",
                    "SMTP_SECURITY": "starttls",
                    "SMTP_USERNAME": "team@agency.in",
                    "SMTP_PASSWORD": "app-password-demo",
                    "EMAIL_FROM_ADDRESS": "team@agency.in",
                }
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("AQ.MockHotReloadedKey998877", resp.text)
        self.assertNotIn("app-password-demo", resp.text)

        # CDE health reflects live reload cleanly
        cde_health = client.get("/api/cde/health").json()
        self.assertEqual(cde_health["llm_provider"], "gemini")

        # Email config reflects SMTP credentials live without restart
        email_cfg = client.get("/api/email/config").json()
        self.assertTrue(email_cfg["configured"])
        self.assertTrue(email_cfg["sending_enabled"])

        # Email generator picks up live Gemini key & model
        llm = resolve_email_llm()
        self.assertEqual(llm.name, "gemini")
        self.assertEqual(llm.model, "gemini-3.5-flash-lite")

    @patch("app.services.extraction.requests.post")
    def test_scraper_extraction_accepts_aq_auth_key_via_header(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": '{"official_business_name": "Sunrise Growth", "direct_phones": ["+919876543210"], "verified_emails": ["hello@sunrisegrowth.in"], "primary_services": ["SEO"]}'
                            }
                        ]
                    }
                }
            ]
        }
        mock_post.return_value = mock_resp

        pages = [
            {
                "url": "https://sunrisegrowth.in/contact",
                "page_type": "contact",
                "title": "Contact Sunrise",
                "text": "Reach us at hello@sunrisegrowth.in or +91 98765 43210.",
                "soup": None,
            }
        ]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AQ.MockExtractionAuthKey1234"}):
            clear_failed_gemini_keys_cache()
            prof = _extract_with_ai("https://sunrisegrowth.in", pages)

        self.assertIsNotNone(prof)
        self.assertEqual(prof.official_business_name, "Sunrise Growth")
        _, call_kwargs = mock_post.call_args
        self.assertEqual(call_kwargs["headers"]["x-goog-api-key"], "AQ.MockExtractionAuthKey1234")
        self.assertNotIn("params", call_kwargs)

    def test_test_gemini_connection_with_mock_transport(self):
        captured: list[httpx.Request] = []

        def _ok_handler(req: httpx.Request) -> httpx.Response:
            captured.append(req)
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

        res_ok = probe_gemini_connection(
            api_key="AQ.MockProbeKey4455",
            model="gemini-3.8-flash",
            env_path=self.env_file,
            transport=httpx.MockTransport(_ok_handler),
        )
        self.assertTrue(res_ok["connected"])
        self.assertEqual(res_ok["key_format"], "Google Auth Key (AQ.)")
        self.assertEqual(captured[0].headers["x-goog-api-key"], "AQ.MockProbeKey4455")
        self.assertNotIn("AQ.MockProbeKey4455", str(res_ok))

        def _fail_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": {"message": "API key expired or invalid"}})

        res_fail = probe_gemini_connection(
            api_key="AQ.MockBadKey0000",
            env_path=self.env_file,
            transport=httpx.MockTransport(_fail_handler),
        )
        self.assertFalse(res_fail["connected"])
        self.assertIn("HTTP 401", res_fail["message"])

    def test_ui_serves_env_config_modal_and_script(self):
        client = TestClient(app)
        home_res = client.get("/")
        self.assertEqual(home_res.status_code, 200)
        self.assertIn("envSettingsModal", home_res.text)
        self.assertIn("btnHeaderEnvSettings", home_res.text)
        self.assertIn("btnOpenEnvFromOutreach", home_res.text)
        self.assertIn("env_settings.js", home_res.text)

        js_res = client.get("/static/env_settings.js")
        self.assertEqual(js_res.status_code, 200)
        self.assertIn("/api/settings", js_res.text)


if __name__ == "__main__":
    unittest.main()
