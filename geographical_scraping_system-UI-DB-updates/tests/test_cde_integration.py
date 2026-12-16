"""End-to-end integration tests for Customer Discovery Engine + Dakini Geographical Scraper."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.cde.config import Settings
from app.cde.llm import GeminiProvider, LLMUnavailable, get_llm
from app.cde.research_providers import DakiniCrawlerProvider
from app.cde.schemas import BDADecision, STAGES
from app.cde.store import Store
from app.cde.supervisor import Engine
from app.services.persistence import (
    get_company_by_id,
    init_db,
    list_crm_export_logs,
    save_company,
    save_crm_destination,
)


class _SampleOut(BaseModel):
    answer: str


def _mock_crawl_success(url: str, max_pages: int = 5):
    return {
        "root_url": "https://www.acmedigital.in",
        "domain": "acmedigital.in",
        "status": "completed",
        "error": "",
        "crawled_pages": [
            {
                "url": "https://www.acmedigital.in",
                "page_type": "homepage",
                "title": "Acme Digital - Performance Marketing & SEO Agency Mumbai",
                "text": (
                    "Acme Digital is a full-service Digital Marketing and SEO agency in Mumbai, Maharashtra. "
                    "Founded in 2018 by Aarav Mehta (CEO) and Priya Nair (Co-Founder). "
                    "We help B2B brands and enterprise clients scale Performance Marketing, PPC, and Marketing Automation. "
                    "Our Mumbai headquarters serves clients across Bengaluru and Delhi."
                ),
            },
            {
                "url": "https://www.acmedigital.in/contact",
                "page_type": "contact",
                "title": "Contact Acme Digital",
                "text": (
                    "Reach our Mumbai office at +919820112233 or email hello@acmedigital.in for enterprise proposals. "
                    "We are hiring Performance Marketing specialists and Analytics engineers in Mumbai."
                ),
            },
        ],
        "combined_text": "",
        "page_titles": ["Acme Digital"],
    }


class TestCDEIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.db_path = str(self.tmp_path / "dakini_test.db")
        self._stores: list[Store] = []
        init_db(self.db_path)

    def tearDown(self):
        for st in self._stores:
            st.close()
        self.tmp.cleanup()

    def test_01_gemini_provider_with_mock_transport(self):
        with self.assertRaises(LLMUnavailable):
            get_llm(Settings(llm_provider="gemini", gemini_api_key="your-gemini-api-key-here"))

        def handler(req: httpx.Request) -> httpx.Response:
            self.assertIn("generativelanguage.googleapis.com", str(req.url))
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": '{"answer": "verified"}'}]}}],
                    "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 30},
                },
            )

        prov = GeminiProvider("AIzaMockKeyForUnitTests12345", "gemini-2.0-flash", transport=httpx.MockTransport(handler))
        res = prov.structured(_SampleOut, "sys", "user")
        self.assertEqual(res.answer, "verified")
        self.assertEqual(prov.usage.calls, 1)
        self.assertEqual(prov.usage.input_tokens, 120)
        self.assertEqual(prov.usage.output_tokens, 30)

    def test_02_dakini_crawler_provider_runs_full_6_stage_pipeline_on_general_b2b_company(self):
        cid = save_company(
            {
                "company_id": "acme-digital-acmedigital-in",
                "company_name": "Acme Digital",
                "industry_category": "Digital Marketing",
                "industry_subcategory": "Performance Marketing",
                "city": "Mumbai",
                "state": "Maharashtra",
                "website": "https://www.acmedigital.in",
                "phone": "+919820112233",
                "email": "hello@acmedigital.in",
                "services": ["SEO", "Performance Marketing", "Marketing Automation"],
                "location_type": "headquarters",
                "evidence_items": [
                    {
                        "field_name": "location_verification",
                        "field_value": "Mumbai (headquarters)",
                        "source_url": "https://www.acmedigital.in/contact",
                        "evidence_excerpt": "Acme Digital verified headquarters in Andheri West, Mumbai 400053.",
                    }
                ],
            },
            db_path=self.db_path,
        )

        settings = Settings(
            research_provider="dakini_crawler",
            llm_provider="none",
            database_url=f"sqlite:///{Path(self.db_path).as_posix()}",
            dakini_db_path=self.db_path,
            runs_dir=str(self.tmp_path / "cde_runs"),
        )
        store = Store(settings.database_url, settings.runs_dir)
        self._stores.append(store)
        provider = DakiniCrawlerProvider(db_path=self.db_path, crawl_fn=_mock_crawl_success)
        ev_store = provider.load("Acme Digital", "https://www.acmedigital.in", company_id=cid)
        self.assertGreaterEqual(len(ev_store.docs), 3)  # D1, D2 + DB1

        eng = Engine(settings, store, evidence=ev_store)
        wf = eng.start(
            company="Acme Digital",
            website="https://www.acmedigital.in",
            instruction="Qualify Acme Digital for B2B growth tooling.",
            company_id=cid,
            city="Mumbai",
            industry="Digital Marketing",
        )
        self.assertEqual(wf.status, "AWAITING_BDA", f"Open issues: {wf.open_issues}")
        for stage in STAGES:
            self.assertEqual(wf.stages[stage].status, "APPROVED")
        self.assertTrue(wf.final_review["ready_for_bda"])

        dm_people = wf.stages["decision_makers"].approved_output["people"]
        names = {p["name"] for p in dm_people}
        self.assertIn("Aarav Mehta", names)
        self.assertIn("Priya Nair", names)

        md = wf.stages["reporting"].approved_output["markdown"]
        self.assertIn("Acme Digital", md)
        self.assertNotIn("Sarvam", md)
        self.assertIn("NS-CRM", md)

        # Verify company row in Dakini SQLite was synced with CDE run status & score
        comp = get_company_by_id(cid, db_path=self.db_path)
        self.assertEqual(comp["cde_run_id"], wf.run_id)
        self.assertEqual(comp["bda_status"], "AWAITING_BDA")
        self.assertGreater(comp["cde_score"], 0)

    def test_03_offline_cached_db_evidence_fallback(self):
        cid = save_company(
            {
                "company_id": "offline-co-in",
                "company_name": "Kalinga Media",
                "industry_category": "Digital Marketing",
                "city": "Bhubaneswar",
                "state": "Odisha",
                "website": "https://www.kalingamedia.in",
                "phone": "+916742541122",
                "services": ["SEO", "Social Media Marketing"],
                "location_type": "headquarters",
                "evidence_items": [
                    {
                        "field_name": "services",
                        "field_value": "SEO, Social Media Marketing",
                        "source_url": "https://www.kalingamedia.in",
                        "evidence_excerpt": "Kalinga Media provides SEO and Social Media Marketing services in Bhubaneswar.",
                    }
                ],
            },
            db_path=self.db_path,
        )

        def _fail_crawl(url: str, max_pages: int = 5):
            return {"status": "failed", "error": "Offline network disabled", "crawled_pages": []}

        ev_store = DakiniCrawlerProvider(db_path=self.db_path, crawl_fn=_fail_crawl).load(
            "Kalinga Media", "https://www.kalingamedia.in", company_id=cid
        )
        self.assertIn("DB1", ev_store.docs)
        self.assertEqual(ev_store.docs["DB1"].source_type, "OFFICIAL")

        settings = Settings(
            research_provider="dakini_crawler",
            database_url=f"sqlite:///{Path(self.db_path).as_posix()}",
            dakini_db_path=self.db_path,
            runs_dir=str(self.tmp_path / "cde_runs"),
        )
        store = Store(settings.database_url, settings.runs_dir)
        self._stores.append(store)
        eng = Engine(settings, store, evidence=ev_store)
        wf = eng.start("Kalinga Media", "https://www.kalingamedia.in", company_id=cid, city="Bhubaneswar", industry="Digital Marketing")
        self.assertEqual(wf.status, "AWAITING_BDA", f"Open issues: {wf.open_issues}")

    def test_04_unified_fastapi_endpoints_action_gate_and_ui_serving(self):
        cid = save_company(
            {
                "company_id": "acme-api-in",
                "company_name": "Acme Digital",
                "industry_category": "Digital Marketing",
                "city": "Mumbai",
                "state": "Maharashtra",
                "website": "https://www.acmedigital.in",
                "phone": "+919820112233",
                "services": ["SEO", "Performance Marketing"],
                "location_type": "headquarters",
            },
            db_path=self.db_path,
        )
        dest = save_crm_destination(
            customer_name="Mumbai CRM Hook",
            target_url="https://crm.example.test/webhook",
            city_filter="Mumbai",
            db_path=self.db_path,
        )

        from app.main import app, get_cde_engine
        from app.cde.api import build_cde_router

        settings = Settings(
            research_provider="dakini_crawler",
            llm_provider="none",
            database_url=f"sqlite:///{Path(self.db_path).as_posix()}",
            dakini_db_path=self.db_path,
            runs_dir=str(self.tmp_path / "cde_runs"),
        )
        store = Store(settings.database_url, settings.runs_dir)
        self._stores.append(store)
        test_engine = Engine(settings, store)

        client = TestClient(app)
        # Verify Dakini home page & built React CDE Workbench /cde
        r_home = client.get("/")
        self.assertEqual(r_home.status_code, 200)
        self.assertIn("CDE Workbench", r_home.text)

        r_cde = client.get("/cde")
        self.assertEqual(r_cde.status_code, 200)
        self.assertIn("Customer Discovery Engine", r_cde.text)

        # Swap app.state.cde_engine temporarily to isolated temp DB engine for API flow test
        orig_engine = getattr(app.state, "cde_engine", None)
        try:
            with patch("app.cde.research_providers.crawl_website", side_effect=_mock_crawl_success):
                # Re-bind router dependencies by overriding app.state.cde_engine on an isolated FastAPI app with build_cde_router
                from fastapi import FastAPI
                sub_app = FastAPI()
                sub_app.include_router(build_cde_router(test_engine), prefix="/api/cde")
                sub_client = TestClient(sub_app)

                comps = sub_client.get("/api/cde/companies?city=Mumbai").json()
                self.assertEqual(len(comps), 1)
                self.assertEqual(comps[0]["company_id"], cid)

                run_res = sub_client.post(
                    "/api/cde/runs",
                    json={
                        "company_id": cid,
                        "company": "Acme Digital",
                        "website": "https://www.acmedigital.in",
                        "city": "Mumbai",
                        "industry": "Digital Marketing",
                        "research_provider": "dakini_crawler",
                    },
                )
                self.assertEqual(run_res.status_code, 200)
                run_id = run_res.json()["run_id"]
                self.assertEqual(run_res.json()["status"], "AWAITING_BDA")

                # ActionGate must block before BDA approval
                blocked = sub_client.post(f"/api/cde/runs/{run_id}/actions/NS-CRM?actor=Swastik")
                self.assertEqual(blocked.status_code, 409)

                # BDA approves report + NS-CRM step
                dec = sub_client.post(
                    f"/api/cde/runs/{run_id}/bda-decision",
                    json={
                        "decision": "APPROVE",
                        "actor": "Swastik",
                        "comments": "Verified Mumbai agency; sync to CRM.",
                        "next_step_decisions": {"NS-CRM": True},
                    },
                )
                self.assertEqual(dec.status_code, 200)
                self.assertEqual(dec.json()["status"], "APPROVED_BY_BDA")

                # ActionGate executes NS-CRM after approval -> dispatches to CRM mock
                with patch("app.services.crm_service.requests.post") as mock_post:
                    mock_post.return_value.status_code = 200
                    mock_post.return_value.text = '{"ok": true}'
                    act = sub_client.post(f"/api/cde/runs/{run_id}/actions/NS-CRM?actor=Swastik")
                    self.assertEqual(act.status_code, 200)
                    self.assertTrue(act.json()["success"])
                    self.assertIn("1/1 CRM destination", act.json()["message"])
                    self.assertTrue(mock_post.called)

                logs = list_crm_export_logs(destination_id=dest["destination_id"], db_path=self.db_path)
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0]["trigger_type"], "bda_approved_cde")
                self.assertEqual(logs[0]["status"], "success")
        finally:
            app.state.cde_engine = orig_engine

    def test_05_scrape_endpoint_auto_triggers_cde_top_n(self):
        from app.main import app, scrape
        from app.models import ScrapeRequest

        settings = Settings(
            research_provider="dakini_crawler",
            llm_provider="none",
            database_url=f"sqlite:///{Path(self.db_path).as_posix()}",
            dakini_db_path=self.db_path,
            runs_dir=str(self.tmp_path / "cde_runs"),
        )
        store = Store(settings.database_url, settings.runs_dir)
        self._stores.append(store)
        test_engine = Engine(settings, store)

        orig_engine = getattr(app.state, "cde_engine", None)
        app.state.cde_engine = test_engine
        try:
            mock_pipeline_res = {
                "requested_city": "Mumbai",
                "requested_category": "Digital Marketing",
                "discovered": 2,
                "qualified": 1,
                "leads": [
                    {
                        "company_name": "Acme Digital",
                        "sector": "Digital Marketing",
                        "city": "Mumbai",
                        "state": "Maharashtra",
                        "website": "https://www.acmedigital.in",
                        "phone": "+919820112233",
                        "lead_quality_score": 85,
                    }
                ],
                "csv_file": "data/mumbai_digital_marketing_leads.csv",
            }
            with patch("app.main.run_pipeline", return_value=mock_pipeline_res), \
                 patch("app.services.persistence.reset_city_scrape_state"), \
                 patch("app.cde.research_providers.crawl_website", side_effect=_mock_crawl_success):
                res = scrape(ScrapeRequest(city="Mumbai", category="Digital Marketing", limit=5, run_cde_top_n=1))
            self.assertEqual(len(res["cde_runs_triggered"]), 1)
            self.assertEqual(res["cde_runs_triggered"][0]["company"], "Acme Digital")
            self.assertEqual(res["cde_runs_triggered"][0]["status"], "AWAITING_BDA")
        finally:
            app.state.cde_engine = orig_engine


if __name__ == "__main__":
    unittest.main()
