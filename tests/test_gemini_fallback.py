"""Verification tests for Gemini API integration, token-limit reduction, and Regex/deterministic fallbacks.

Tests cover:
1. Scraper extraction (app.services.extraction):
   - Rate limit (HTTP 429) -> Regex fallback without poisoning API key cache.
   - Token limit (HTTP 400) -> reduced digest retry succeeds.
   - Token limit (HTTP 400) persisting after reduction -> clean Regex fallback.
   - Timeout (requests.exceptions.Timeout) & API error (HTTP 500) -> clean Regex fallback.
   - Multi-lead workflow isolation (1 failed Gemini lead does not stop subsequent leads).
2. CDE LLM Provider & downstream workflows (app.cde.llm, research, client_discovery, email_generator):
   - Token limit (HTTP 400) -> automatic prompt trimming retry succeeds.
   - Rate limit (HTTP 429) & timeout -> graceful fallback to deterministic/Regex output
     across CDE Research, Client Discovery, and Email Outreach.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import httpx
import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel

from app.cde.llm import GeminiProvider, LLMUnavailable
from app.cde.client_discovery import discover_company_clients
from app.email_outreach.email_generator import generate_personalized_email
from app.services.extraction import (
    clear_failed_gemini_keys_cache,
    extract_business_data,
)


def _sample_pages(extra_padding: int = 0) -> list[dict]:
    html = (
        "<html><head><title>Orbit Digital Agency - Mumbai</title></head><body>"
        "<h1>Orbit Digital Agency</h1>"
        "<p>Founded in 2017 in Bandra West, Mumbai, Maharashtra.</p>"
        "<p>Our Founder & CEO Ananya Sharma leads a team of 25+ professionals offering SEO and Performance Marketing.</p>"
        "<a href='tel:+919820012345'>Call Us</a> "
        "<a href='mailto:hello@orbitdigital.in'>Email Us</a>"
        f"<p>{'digital marketing strategy ' * extra_padding}</p>"
        "</body></html>"
    )
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    return [
        {
            "url": "https://orbitdigital.in",
            "page_type": "homepage",
            "title": "Orbit Digital Agency - Mumbai",
            "text": text,
            "soup": soup,
        },
        {
            "url": "https://orbitdigital.in/about",
            "page_type": "about",
            "title": "About Orbit Digital",
            "text": text,
            "soup": soup,
        },
        {
            "url": "https://orbitdigital.in/services",
            "page_type": "services",
            "title": "Services",
            "text": "SEO, PPC Management, Social Media Marketing. " + ("content " * extra_padding),
            "soup": soup,
        },
    ]


class TestScraperGeminiAndRegexFallback(unittest.TestCase):
    def setUp(self) -> None:
        clear_failed_gemini_keys_cache()

    def tearDown(self) -> None:
        clear_failed_gemini_keys_cache()

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-api-key", "GEMINI_MODEL": "gemini-3.5-flash-lite"})
    @patch("app.services.extraction.requests.post")
    def test_rate_limit_429_falls_back_to_regex_and_does_not_poison_key(self, mock_post):
        resp_429 = MagicMock(ok=False, status_code=429, text='{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}')
        ai_ok_payload = {
            "official_business_name": "Orbit Digital AI",
            "decision_makers": [{"name": "Ananya Sharma", "role": "Founder & CEO"}],
            "direct_phones": ["+919820012345"],
            "verified_emails": ["hello@orbitdigital.in"],
            "year_founded": 2017,
            "team_size_bracket": "11-50",
            "primary_services": ["SEO", "Performance Marketing"],
            "physical_address": {"city": "Mumbai", "state": "Maharashtra", "locality": "Bandra West", "pin": ""},
        }
        resp_200 = MagicMock(ok=True, status_code=200)
        resp_200.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps(ai_ok_payload)}]}}]
        }
        mock_post.side_effect = [resp_429, resp_200]

        pages = _sample_pages()
        # Lead 1 hits 429 -> seamless Regex fallback
        lead1 = extract_business_data("https://orbitdigital.in", pages, city="Mumbai", state="Maharashtra")
        self.assertEqual(lead1["phone"], "+919820012345")
        self.assertEqual(lead1["email"], "hello@orbitdigital.in")
        self.assertEqual(lead1["company_age"], "Founded 2017")
        self.assertTrue(lead1["has_phone"])

        # Lead 2 still uses Gemini (key was NOT blacklisted by 429)
        lead2 = extract_business_data("https://orbitdigital.in", pages, city="Mumbai", state="Maharashtra")
        self.assertEqual(lead2["company_name"], "Orbit Digital AI")
        self.assertEqual(lead2["contact_person"], "Ananya Sharma")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-api-key", "GEMINI_MODEL": "gemini-3.5-flash-lite"})
    @patch("app.services.extraction.requests.post")
    def test_token_limit_400_retries_with_reduced_digest_and_succeeds(self, mock_post):
        resp_tok = MagicMock(
            ok=False,
            status_code=400,
            text='{"error":{"code":400,"message":"The input token count exceeds the maximum number of tokens allowed."}}',
        )
        ai_ok_payload = {
            "official_business_name": "Orbit Digital Reduced",
            "decision_makers": [{"name": "Ananya Sharma", "role": "CEO"}],
            "direct_phones": ["+919820012345"],
            "verified_emails": ["hello@orbitdigital.in"],
            "year_founded": 2017,
            "team_size_bracket": "11-50",
            "primary_services": ["SEO"],
            "physical_address": None,
        }
        resp_200 = MagicMock(ok=True, status_code=200)
        resp_200.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps(ai_ok_payload)}]}}]
        }
        mock_post.side_effect = [resp_tok, resp_200]

        data = extract_business_data("https://orbitdigital.in", _sample_pages(extra_padding=400), city="Mumbai")
        self.assertEqual(mock_post.call_count, 2)
        first_prompt = mock_post.call_args_list[0].kwargs["json"]["contents"][0]["parts"][0]["text"]
        second_prompt = mock_post.call_args_list[1].kwargs["json"]["contents"][0]["parts"][0]["text"]
        self.assertLess(len(second_prompt), len(first_prompt))
        self.assertEqual(data["company_name"], "Orbit Digital Reduced")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-api-key", "GEMINI_MODEL": "gemini-3.5-flash-lite"})
    @patch("app.services.extraction.requests.post")
    def test_persistent_token_limit_falls_back_to_regex(self, mock_post):
        resp_tok = MagicMock(
            ok=False,
            status_code=400,
            text='{"error":{"code":400,"message":"Request payload exceeds maximum context window tokens"}}',
        )
        mock_post.return_value = resp_tok

        data = extract_business_data("https://orbitdigital.in", _sample_pages(extra_padding=400), city="Mumbai")
        self.assertEqual(mock_post.call_count, 2)  # initial + reduced retry
        self.assertEqual(data["phone"], "+919820012345")
        self.assertEqual(data["email"], "hello@orbitdigital.in")
        self.assertEqual(data["company_age"], "Founded 2017")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-api-key", "GEMINI_MODEL": "gemini-3.5-flash-lite"})
    @patch("app.services.extraction.requests.post")
    def test_timeout_and_500_fall_back_to_regex(self, mock_post):
        mock_post.side_effect = requests.exceptions.Timeout("Read timed out")
        data_t = extract_business_data("https://orbitdigital.in", _sample_pages(), city="Mumbai")
        self.assertEqual(data_t["phone"], "+919820012345")
        self.assertEqual(data_t["email"], "hello@orbitdigital.in")

        mock_post.side_effect = None
        mock_post.return_value = MagicMock(ok=False, status_code=500, text="Internal Server Error")
        data_500 = extract_business_data("https://orbitdigital.in", _sample_pages(), city="Mumbai")
        self.assertEqual(data_500["phone"], "+919820012345")
        self.assertEqual(data_500["email"], "hello@orbitdigital.in")


class TestCDEAndEmailGeminiFallbacks(unittest.TestCase):
    def test_cde_gemini_provider_reduces_prompt_on_token_limit_and_succeeds(self):
        class _MiniSchema(BaseModel):
            summary: str

        seen_lengths: list[int] = []

        def handler(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            user_txt = body["contents"][0]["parts"][0]["text"]
            seen_lengths.append(len(user_txt))
            if len(seen_lengths) == 1:
                return httpx.Response(
                    400,
                    json={"error": {"code": 400, "message": "Input token count exceeds maximum context length"}},
                )
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": '{"summary":"ok-after-trim"}'}]}}],
                    "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 12},
                },
            )

        prov = GeminiProvider("AQ.fake-key-for-mock", model="gemini-3.5-flash-lite", transport=httpx.MockTransport(handler))
        out = prov.structured(_MiniSchema, "Return JSON.", "long evidence " * 300)
        self.assertEqual(out.summary, "ok-after-trim")
        self.assertEqual(len(seen_lengths), 2)
        self.assertLess(seen_lengths[1], seen_lengths[0])

    def test_client_discovery_falls_back_to_deterministic_on_rate_limit(self):
        def handler_429(req: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})

        prov = GeminiProvider("AQ.fake-key-for-mock", model="gemini-3.5-flash-lite", transport=httpx.MockTransport(handler_429))

        html = (
            "<html><head><title>Our Clients - Spark Agency</title></head><body>"
            "<h2>Clients We Work With</h2>"
            "<p>Case Study: How we scaled Acme Foods Pvt Ltd (https://acmefoods.in) organic traffic by 3x.</p>"
            "<img alt='FreshBite Retail logo' src='/logos/freshbite.png' />"
            "</body></html>"
        )
        soup = BeautifulSoup(html, "html.parser")
        fake_crawl = lambda url, **kw: {
            "status": "completed",
            "crawled_pages": [
                {
                    "url": "https://sparkagency.in/clients",
                    "page_type": "case_studies",
                    "title": "Our Clients - Spark Agency",
                    "text": soup.get_text(" ", strip=True),
                    "html": html,
                    "soup": soup,
                }
            ],
        }

        with tempfile.TemporaryDirectory() as td:
            res = discover_company_clients(
                "Spark Agency",
                "https://sparkagency.in",
                use_llm=True,
                llm=prov,
                db_path=os.path.join(td, "clients.db"),
                crawl_fn=fake_crawl,
            )
            self.assertEqual(res["extraction_method"], "deterministic")
            self.assertGreaterEqual(res["clients_discovered"], 1)
            self.assertTrue(any("429" in w or "skipped" in w.lower() for w in res["warnings"]))

    def test_email_generator_falls_back_to_deterministic_on_timeout(self):
        def handler_timeout(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Simulated Gemini timeout")

        prov = GeminiProvider("AQ.fake-key-for-mock", model="gemini-3.5-flash-lite", transport=httpx.MockTransport(handler_timeout))

        context = {
            "company": {
                "company_name": "Orbit Digital Agency",
                "industry_category": "Digital Marketing",
                "industry_subcategory": "SEO Agencies",
                "city": "Mumbai",
                "locality": "Bandra West",
                "website": "https://orbitdigital.in",
            },
            "decision_maker": {"name": "Ananya Sharma", "role": "Founder", "verified": True, "conflict_detected": False},
            "offerings_observed": ["SEO", "Performance Marketing"],
            "evidence_citations": [
                {"source_id": "E1", "source_type": "website", "field_name": "services", "quote": "SEO and Performance Marketing"}
            ],
            "cde_research": {
                "available": True,
                "cde_run_id": "run_1",
                "cde_score": 82.0,
                "cde_tier": "Tier 1",
                "business_model": "B2B agency",
                "inferred_opportunities": [],
                "conflicts": [],
                "uncertainties": [],
            },
            "sender": {
                "sender_name": "Rohan Patel",
                "sender_email": "rohan@dakini.ai",
                "designation": "Growth Lead",
                "company_name": "Dakini AI",
                "company_description": "B2B lead intelligence",
                "promoted_offering": "Automated B2B Account Research",
                "value_proposition": "Cut manual prospect research time",
                "usp": "Evidence-grounded briefs",
                "preferred_tone": "professional",
                "call_to_action": "Open to a 10-minute chat this week?",
            },
        }

        out = generate_personalized_email(
            context,
            unsubscribe_url="http://127.0.0.1:8000/api/email/unsubscribe/testtok",
            use_llm=True,
            llm=prov,
        )
        self.assertEqual(out["personalization_context"]["generation_mode"], "deterministic_fallback")
        self.assertIn("llm_unavailable", out["personalization_context"]["fallback_reason"])
        self.assertTrue(bool(out["subject"]))
        self.assertTrue(bool(out["body_text"]))
        self.assertIn("Orbit Digital Agency", out["body_text"])


if __name__ == "__main__":
    unittest.main()
