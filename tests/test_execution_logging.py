"""Unit and integration tests for centralized structured execution logging & request tracing."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.cde.config import Settings as CDESettings
from app.cde.evidence import EvidenceStore
from app.cde.store import Store as CDEStore
from app.cde.supervisor import Engine as CDEEngine
from app.logging_config import (
    EXECUTION_LOG_FILE,
    clear_recent_execution_logs,
    configure_execution_logging,
    get_recent_execution_logs,
    log_execution,
    redact_secrets,
)
from app.main import app
from app.services.extraction import clear_failed_gemini_keys_cache, extract_business_data


class TestExecutionLogging(unittest.TestCase):
    def setUp(self) -> None:
        configure_execution_logging()
        clear_recent_execution_logs()
        clear_failed_gemini_keys_cache()

    def test_secret_redaction_never_leaks_api_keys(self):
        raw_msg = "Failed using AQ.Ab8RN6FakeSecretKey1234567890 and AIzaSyFakeKey123456789012345 and Bearer tok_secret_1234567890"
        cleaned = redact_secrets(raw_msg)
        self.assertNotIn("AQ.Ab8RN6", cleaned)
        self.assertNotIn("AIzaSyFakeKey", cleaned)
        self.assertNotIn("tok_secret_1234567890", cleaned)
        self.assertIn("[REDACTED]", cleaned)

        test_logger = logging.getLogger("dakini.test_redact")
        log_execution(
            test_logger,
            "REDACT_TEST",
            raw_msg,
            api_key="AQ.Ab8RN6ShouldNeverAppear12345",
            tokens_in=120,
            tokens_out=40,
        )
        logs = get_recent_execution_logs(event="REDACT_TEST")
        self.assertEqual(len(logs), 1)
        entry = logs[0]
        self.assertEqual(entry["details"]["api_key"], "[REDACTED]")
        self.assertEqual(entry["details"]["tokens_in"], 120)
        self.assertNotIn("AQ.Ab8RN6", entry["message"])

    def test_http_middleware_sets_request_id_and_logs_recent_endpoint(self):
        with TestClient(app) as client:
            r = client.get("/api/health", headers={"X-Request-ID": "trace-demo-01"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers.get("x-request-id"), "trace-demo-01")

            logs_resp = client.get("/api/logs/recent", params={"event": "HTTP_REQUEST", "limit": 20})
            self.assertEqual(logs_resp.status_code, 200)
            data = logs_resp.json()
            self.assertGreaterEqual(data["count"], 1)
            match = [x for x in data["logs"] if x["request_id"] == "trace-demo-01" and x["details"].get("path") == "/api/health"]
            self.assertTrue(match, f"Expected logged /api/health request with trace-demo-01, got: {data['logs'][:5]}")
            self.assertEqual(match[0]["details"]["status_code"], 200)

        # Verify JSONL file has valid JSON lines
        self.assertTrue(Path(EXECUTION_LOG_FILE).exists())
        last_line = Path(EXECUTION_LOG_FILE).read_text(encoding="utf-8").strip().splitlines()[-1]
        parsed = json.loads(last_line)
        self.assertIn("timestamp", parsed)
        self.assertIn("event", parsed)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-api-key", "GEMINI_MODEL": "gemini-3.5-flash-lite"})
    @patch("app.services.extraction.requests.post")
    def test_extraction_logs_gemini_fallback_and_completion(self, mock_post):
        mock_post.return_value = MagicMock(ok=False, status_code=429, text="RESOURCE_EXHAUSTED")
        pages = [{
            "url": "https://logtestagency.in",
            "page_type": "homepage",
            "title": "LogTest Agency",
            "text": "Call +91 98200 11223 or email hi@logtestagency.in",
            "soup": None,
        }]
        extract_business_data("https://logtestagency.in", pages, city="Mumbai")
        events = [x["event"] for x in get_recent_execution_logs(logger_prefix="dakini.extraction", limit=20)]
        self.assertIn("GEMINI_EXTRACTION_START", events)
        self.assertIn("GEMINI_FALLBACK_TO_REGEX", events)
        self.assertIn("EXTRACTION_COMPLETE", events)

    def test_cde_supervisor_logs_all_6_stages(self):
        root = Path(__file__).resolve().parents[1]
        corpus = root / "data" / "evidence" / "sarvam"
        with tempfile.TemporaryDirectory() as td:
            s = CDESettings(
                corpus_dir=str(root / "data" / "evidence"),
                runs_dir=str(Path(td) / "runs"),
                database_url=f"sqlite:///{Path(td).as_posix()}/log_cde.db",
                llm_provider="none",
            )
            eng = CDEEngine(s, CDEStore(s.database_url, s.runs_dir), evidence=EvidenceStore.from_dir(corpus))
            try:
                wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="log-cde-run")
                self.assertEqual(wf.status, "COMPLETED")
            finally:
                eng.db.engine.dispose()

        cde_logs = get_recent_execution_logs(logger_prefix="dakini.cde.supervisor", limit=50)
        events = [x["event"] for x in cde_logs]
        self.assertIn("CDE_RUN_STARTED", events)
        self.assertIn("CDE_RUN_FINISHED", events)
        finished_stages = {x["details"].get("stage") for x in cde_logs if x["event"] == "CDE_STAGE_FINISHED"}
        self.assertEqual(
            finished_stages,
            {"discovery", "research", "decision_makers", "qualification", "verification", "reporting"},
        )


if __name__ == "__main__":
    unittest.main()
