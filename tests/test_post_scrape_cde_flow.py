"""Tests for post-scrape CDE chaining telemetry, Top-N configuration, and UI auto-redirect wiring."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app, trigger_cde_for_top_leads
from app.models import CampaignStartRequest, CampaignStatusResponse, ScrapeRequest
from app.services.autonomous_worker import AutonomousScraperEngine


class TestPostScrapeCdeFlow(unittest.TestCase):
    def test_models_allow_configurable_top_n_up_to_100_and_cde_status_field(self):
        s_req = ScrapeRequest(city="Chennai", category="Digital Marketing", run_cde_top_n=50, run_cde_async=True)
        self.assertEqual(s_req.run_cde_top_n, 50)
        self.assertTrue(s_req.run_cde_async)

        c_req = CampaignStartRequest(city="Chennai", category="Digital Marketing", run_cde_top_n=20, run_cde_async=True)
        self.assertEqual(c_req.run_cde_top_n, 20)

        st = CampaignStatusResponse(
            is_active=False,
            status="completed",
            cde_runs_triggered=[{"run_id": "abc123", "company": "RankRaze", "status": "COMPLETED"}],
        )
        self.assertEqual(st.cde_runs_triggered[0]["run_id"], "abc123")

    def test_autonomous_engine_records_cde_runs_triggered_and_progress(self):
        import app.services.orchestrator as orch

        eng = AutonomousScraperEngine()
        fake_leads = [
            {"company_id": "c1", "company_name": "Alpha Agency", "website": "https://alpha.in", "city": "Chennai", "sector": "Digital Marketing"},
            {"company_id": "c2", "company_name": "Beta Agency", "website": "https://beta.in", "city": "Chennai", "sector": "Digital Marketing"},
            {"company_id": "c3", "company_name": "Gamma Agency", "website": "https://gamma.in", "city": "Chennai", "sector": "Digital Marketing"},
            {"company_id": "c4", "company_name": "Delta Agency", "website": "https://delta.in", "city": "Chennai", "sector": "Digital Marketing"},
            {"company_id": "c5", "company_name": "Epsilon Agency", "website": "https://epsilon.in", "city": "Chennai", "sector": "Digital Marketing"},
        ]

        def _fake_trigger(leads, top_n, **kwargs):
            cb = kwargs.get("progress_cb")
            out = []
            for idx, l in enumerate(leads[:top_n], start=1):
                if cb:
                    cb(idx, min(top_n, len(leads)), l["company_name"])
                out.append({"run_id": f"run_{idx}", "company": l["company_name"], "status": "COMPLETED"})
            return out

        with patch.object(
            orch,
            "execute_multi_locality_campaign",
            return_value={"qualified": 5, "leads_with_phone": 5, "duration_seconds": 1.2, "leads": fake_leads},
        ), patch("app.main.trigger_cde_for_top_leads", side_effect=_fake_trigger), patch(
            "app.email_outreach.email_campaign.schedule_scrape_completion_hook",
            return_value=[],
        ):
            started = eng.start_campaign(city="Chennai", category="Digital Marketing", target_limit=50, run_cde_top_n=5)
            self.assertTrue(started)
            eng._campaign_thread.join(timeout=5)

        st = eng.get_campaign_status()
        self.assertEqual(st["status"], "completed")
        self.assertEqual(len(st["cde_runs_triggered"]), 5)
        self.assertEqual(st["cde_runs_triggered"][0]["run_id"], "run_1")
        self.assertIn("5 CDE run(s)", st["active_message"])

    def test_trigger_cde_for_top_leads_respects_custom_top_n_and_progress_cb(self):
        leads = [
            {"company_id": f"id_{i}", "company_name": f"Co {i}", "website": f"https://co{i}.in"}
            for i in range(6)
        ]
        cb_calls = []

        class _FakeWF:
            def __init__(self, idx):
                self.run_id = f"wf_{idx}"
                self.status = "COMPLETED"
                self.company_id = f"id_{idx}"
                self.unified_priority_score = 80.0
                self.priority_band = "P1_IMMEDIATE"
                self.stages = {}

        class _FakeEng:
            class settings:
                dakini_db_path = ":memory:"

            def __init__(self):
                self.count = 0

            def start(self, **kwargs):
                self.count += 1
                return _FakeWF(self.count)

        fake_eng = _FakeEng()
        with patch("app.main.get_cde_engine", return_value=fake_eng), patch(
            "app.main._cde_run_summary",
            side_effect=lambda wf: {"run_id": wf.run_id, "status": wf.status, "reported_score": 82.0, "reported_tier": "HIGH_PRIORITY"},
        ):
            out = trigger_cde_for_top_leads(
                leads,
                top_n=5,
                progress_cb=lambda i, t, c: cb_calls.append((i, t, c)),
            )

        self.assertEqual(len(out), 5)
        self.assertEqual(len(cb_calls), 5)
        self.assertEqual(cb_calls[0], (1, 5, "Co 0"))
        self.assertEqual(cb_calls[4], (5, 5, "Co 4"))

    def test_dashboard_html_and_js_expose_top_n_and_auto_redirect(self):
        client = TestClient(app)
        html = client.get("/").text
        self.assertIn('id="runCdeTopN"', html)
        self.assertIn('id="runCdeTopNCount"', html)
        self.assertIn('id="autoRedirectCde"', html)

        js = client.get("/static/app.js").text
        self.assertIn("finalizeScrapeWithCdeUI", js)
        self.assertIn("loadCdeRunsSummary()", js)
        self.assertIn("/cde?run_id=", js)


if __name__ == "__main__":
    unittest.main()
