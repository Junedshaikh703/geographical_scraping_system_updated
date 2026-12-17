"""Automated tests for the Client Discovery Flow (discovery, noise filtering, Gemini AI, enrichment, CDE chaining, and API)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app.cde.api import create_app
from app.cde.client_discovery import discover_company_clients, enrich_discovered_client
from app.cde.config import Settings
from app.cde.llm import GeminiProvider
from app.cde.store import Store
from app.cde.supervisor import Engine
from app.services.persistence import get_company_by_id, init_db, list_discovered_clients


AGENCY_CLIENTS_HTML = """
<html>
<head><title>Apex Digital Agency - Our Clients &amp; Case Studies</title></head>
<body>
  <header>
    <img src="/assets/apex-digital-logo.png" alt="Apex Digital Agency" />
    <img src="/badges/google-partner.png" alt="Google Premier Partner" />
    <img src="/badges/meta-business.png" alt="Meta Business Partner" />
  </header>
  <section id="our-clients" class="clients-grid">
    <h2>Trusted By Leading Brands</h2>
    <a href="https://www.medicarehospitals.in/"><img src="/logos/medicare-logo.png" alt="MediCare Hospitals" /></a>
    <img src="/logos/kalinga-steel-logo.svg" alt="" />
    <img src="/logos/shopify-partner-badge.png" alt="Shopify Partner" />
    <img src="/logos/img_001.png" alt="" />
    <img src="https://avatars.githubusercontent.com/u/53302997" alt="@amansrivstv" />
    <a href="https://cal.com/team/apex/partner-program-demo">Contact Sales.</a>
    <a href="https://www.facebook.com/apexdigital">Facebook</a>
  </section>
  <section class="case-studies">
    <h2>Featured Case Studies</h2>
    <p>Case Study: UrbanNest Realty - We scaled qualified property inquiries by 3x using SEO and Google Ads.</p>
    <p>"Apex Digital transformed our online sales pipeline." — Priya Sharma, Head of Marketing at FreshCart Foods.</p>
    <a href="https://www.urbannestrealty.in/">UrbanNest Realty</a>
  </section>
</body>
</html>
"""

CLIENT_SITE_HTML = """
<html>
<head><title>MediCare Hospitals | Multispeciality Healthcare in Bhubaneswar</title></head>
<body>
  <h1>MediCare Hospitals</h1>
  <p>MediCare Hospitals is a leading multispeciality hospital group in Bhubaneswar, Odisha (PIN 751007).</p>
  <p>Founded in 2012, led by Dr. Rajesh Patnaik (Managing Director).</p>
  <p>We offer Healthcare, Diagnostics, Telemedicine, and Patient CRM portals.</p>
  <p>Contact us at <a href="tel:+919861012345">+91 98610 12345</a> or <a href="mailto:care@medicarehospitals.in">care@medicarehospitals.in</a>.</p>
</body>
</html>
"""


def _fake_agency_crawl(url: str, max_pages: int = 8, **kwargs):
    soup = BeautifulSoup(AGENCY_CLIENTS_HTML, "html.parser")
    return {
        "root_url": url,
        "domain": "apexdigital.in",
        "status": "completed",
        "error": "",
        "crawled_pages": [
            {
                "url": "https://www.apexdigital.in/clients",
                "page_type": "case_studies",
                "title": "Apex Digital Agency - Our Clients & Case Studies",
                "text": soup.get_text(" | ", strip=True),
                "soup": soup,
            }
        ],
        "combined_text": soup.get_text(" ", strip=True),
        "page_titles": ["Apex Digital Agency - Our Clients & Case Studies"],
    }


def _fake_client_crawl(url: str, max_pages: int = 4, **kwargs):
    soup = BeautifulSoup(CLIENT_SITE_HTML, "html.parser")
    return {
        "root_url": url,
        "domain": "medicarehospitals.in",
        "status": "completed",
        "error": "",
        "crawled_pages": [
            {
                "url": "https://www.medicarehospitals.in/",
                "page_type": "homepage",
                "title": "MediCare Hospitals",
                "text": soup.get_text(" | ", strip=True),
                "soup": soup,
            }
        ],
        "combined_text": soup.get_text(" ", strip=True),
        "page_titles": ["MediCare Hospitals"],
    }


def test_deterministic_client_discovery_filters_noise_and_extracts_proof():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        init_db(db_path)

        res = discover_company_clients(
            company="Apex Digital Agency",
            website="https://www.apexdigital.in/",
            use_llm=False,
            db_path=db_path,
            crawl_fn=_fake_agency_crawl,
        )

        assert res["pages_crawled"] == 1
        assert res["extraction_method"] == "deterministic"
        names = {c["client_name"].lower() for c in res["clients"]}

        # Real clients discovered from logo alt, logo filename, outbound link, case study, and testimonial
        assert "medicare hospitals" in names
        assert "kalinga steel" in names
        assert "urbannest realty" in names
        assert "freshcart foods" in names

        # Noise badges, generic filenames, social handles, booking links, and target company itself are excluded
        for forbidden in (
            "google premier partner", "meta business partner", "shopify partner",
            "facebook", "apex digital agency", "img 001", "contact sales", "contact sales.", "@amansrivstv", "amansrivstv",
        ):
            assert forbidden not in names

        # Verify outbound link preserved on MediCare Hospitals
        medicare = next(c for c in res["clients"] if c["client_name"].lower() == "medicare hospitals")
        assert medicare["client_website"] == "https://www.medicarehospitals.in/"
        assert medicare["evidence_url"] == "https://www.apexdigital.in/clients"


def test_gemini_client_discovery_rejects_hallucinations_and_tracks_tokens():
    def _mock_gemini(request: httpx.Request) -> httpx.Response:
        body = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "clients": [
                                            {
                                                "client_name": "UrbanNest Realty",
                                                "client_website": "https://www.urbannestrealty.in/",
                                                "client_industry": "Real Estate",
                                                "service_provided": "SEO and Google Ads",
                                                "relationship_type": "case_study",
                                                "evidence_type": "case_study_text",
                                                "evidence_url": "https://www.apexdigital.in/clients",
                                                "evidence_snippet": "Case Study: UrbanNest Realty - We scaled qualified property inquiries by 3x using SEO and Google Ads.",
                                                "confidence": 0.92,
                                            },
                                            {
                                                "client_name": "Hallucinated Corp XYZ",
                                                "client_website": "https://hallucinated.example/",
                                                "client_industry": "Tech",
                                                "service_provided": "AI",
                                                "relationship_type": "client",
                                                "evidence_type": "case_study_text",
                                                "evidence_url": "https://www.apexdigital.in/clients",
                                                "evidence_snippet": "Invented quote",
                                                "confidence": 0.95,
                                            },
                                            {
                                                "client_name": "Google Partner",
                                                "client_website": "",
                                                "client_industry": "",
                                                "service_provided": "",
                                                "relationship_type": "partner",
                                                "evidence_type": "client_logo",
                                                "evidence_url": "https://www.apexdigital.in/clients",
                                                "evidence_snippet": "Google Premier Partner",
                                                "confidence": 0.9,
                                            },
                                        ]
                                    }
                                )
                            }
                        ]
                    }
                }
            ],
            "usageMetadata": {"promptTokenCount": 320, "candidatesTokenCount": 140},
        }
        return httpx.Response(200, json=body)

    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        init_db(db_path)
        llm = GeminiProvider(api_key="test-key", model="gemini-3.8-flash", transport=httpx.MockTransport(_mock_gemini))

        res = discover_company_clients(
            company="Apex Digital Agency",
            website="https://www.apexdigital.in/",
            use_llm=True,
            llm=llm,
            db_path=db_path,
            crawl_fn=_fake_agency_crawl,
        )

        assert res["extraction_method"] == "gemini+deterministic"
        assert res["llm_calls"] == 1
        assert res["llm_input_tokens"] == 320
        assert res["llm_output_tokens"] == 140

        names = {c["client_name"].lower() for c in res["clients"]}
        assert "urbannest realty" in names
        assert "hallucinated corp xyz" not in names
        assert "google partner" not in names

        urban = next(c for c in res["clients"] if c["client_name"].lower() == "urbannest realty")
        assert urban["client_industry"] == "Real Estate"
        assert "SEO" in urban["service_provided"]


def test_client_enrichment_saves_to_companies_and_chains_cde(tmp_path: Path):
    db_path = str(tmp_path / "test.db")
    init_db(db_path)

    res = discover_company_clients(
        company="Apex Digital Agency",
        website="https://www.apexdigital.in/",
        use_llm=False,
        db_path=db_path,
        crawl_fn=_fake_agency_crawl,
    )
    medicare = next(c for c in res["clients"] if c["client_name"].lower() == "medicare hospitals")

    settings = Settings(
        llm_provider="none",
        research_provider="dakini_crawler",
        database_url=f"sqlite:///{Path(db_path).as_posix()}",
        dakini_db_path=db_path,
        runs_dir=str(tmp_path / "runs"),
    )
    engine = Engine(settings, Store(settings.database_url, settings.runs_dir))

    from app.cde import research_providers as rp
    orig_crawl = rp.crawl_website
    rp.crawl_website = _fake_client_crawl
    try:
        enr = enrich_discovered_client(
            medicare["client_id"],
            city="Bhubaneswar",
            industry="Healthcare",
            run_cde=True,
            cde_engine=engine,
            db_path=db_path,
            crawl_fn=_fake_client_crawl,
        )

        assert enr["success"] is True
        assert enr["client"]["enrichment_status"] == "researched"
        assert enr["client"]["client_phone"] == "+919861012345"
        assert enr["client"]["client_email"] == "care@medicarehospitals.in"
        assert enr["client"]["client_company_id"]
        assert enr["client"]["client_cde_run_id"]
        assert enr["cde_run"]["status"] == "COMPLETED"

        comp = get_company_by_id(enr["client"]["client_company_id"], db_path=db_path)
        assert comp is not None
        assert comp["phone"] == "+919861012345"

        res2 = discover_company_clients(
            company="Apex Digital Agency",
            website="https://www.apexdigital.in/",
            use_llm=False,
            db_path=db_path,
            crawl_fn=_fake_agency_crawl,
        )
        medicare2 = next(c for c in res2["clients"] if c["client_name"].lower() == "medicare hospitals")
        assert medicare2["enrichment_status"] == "researched"
        assert medicare2["client_cde_run_id"] == enr["client"]["client_cde_run_id"]
    finally:
        rp.crawl_website = orig_crawl
        engine.db.engine.dispose()


def test_client_discovery_rest_api_endpoints(tmp_path: Path):
    db_path = str(tmp_path / "test.db")
    init_db(db_path)
    settings = Settings(
        llm_provider="none",
        research_provider="dakini_crawler",
        database_url=f"sqlite:///{Path(db_path).as_posix()}",
        dakini_db_path=db_path,
        runs_dir=str(tmp_path / "runs"),
    )
    engine = Engine(settings, Store(settings.database_url, settings.runs_dir))
    app = create_app(engine=engine)
    client = TestClient(app)

    from app.cde import client_discovery as cd
    orig_crawl = cd.crawl_website
    cd.crawl_website = _fake_agency_crawl
    try:
        r_disc = client.post(
            "/clients/discover",
            json={"company": "Apex Digital Agency", "website": "https://www.apexdigital.in/", "use_llm": False},
        )
        assert r_disc.status_code == 200
        body = r_disc.json()
        assert body["clients_discovered"] >= 4

        r_list = client.get("/clients", params={"parent_website": "https://www.apexdigital.in/"})
        assert r_list.status_code == 200
        assert len(r_list.json()) >= 4

        r_csv = client.get("/clients/export", params={"parent_website": "https://www.apexdigital.in/"})
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers["content-type"]
        assert "MediCare Hospitals" in r_csv.text

        first_id = r_list.json()[0]["client_id"]
        r_del = client.delete(f"/clients/{first_id}")
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] is True
    finally:
        cd.crawl_website = orig_crawl
        engine.db.engine.dispose()
