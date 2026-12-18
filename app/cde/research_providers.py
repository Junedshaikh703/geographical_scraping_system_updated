"""Pluggable research providers. Each returns an EvidenceStore of real retrieved documents.

local_corpus   : reads previously retrieved documents from disk (data/evidence/<slug>/*.json) with recorded provenance.
dakini_crawler : uses Dakini's SSRF-safe live web crawler + Dakini SQLite company_evidence records.
tavily         : live web search via the Tavily API; requires TAVILY_API_KEY.
auto           : uses local_corpus when a matching corpus directory exists, otherwise dakini_crawler (plus optional tavily press supplement).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from app.config import DATABASE_PATH
from app.services.crawler import crawl_website
from app.services.persistence import (
    find_company_by_website_or_name,
    get_company_by_id,
    get_company_evidence,
)

from .evidence import EvidenceDoc, EvidenceStore, SourceUnavailable


def slug(company: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", company.lower().replace(" ai", "")).strip("-")


def _clean_text_to_lines(raw_text: str, max_lines: int = 80) -> list[str]:
    """Break crawled HTML/JSON-LD/meta text into clean, quotable, deduplicated lines."""
    if not raw_text:
        return []
    # Split on pipe separators (from _extract_rich_page_text), newlines, or sentence boundaries
    chunks = re.split(r"\s*\|\s*|\n+|(?<=[.!?])\s+(?=[A-Z0-9])", raw_text)
    seen: set[str] = set()
    lines: list[str] = []
    for chunk in chunks:
        cleaned = re.sub(r"\s+", " ", chunk).strip(" \t\r\n-|•")
        if len(cleaned) < 18 or len(cleaned) > 450:
            continue
        # Skip raw JSON blobs from JSON-LD if they look like unparsed braces
        if cleaned.startswith("{") and cleaned.endswith("}"):
            continue
        low = cleaned.lower()
        if low in seen:
            continue
        seen.add(low)
        lines.append(cleaned)
        if len(lines) >= max_lines:
            break
    return lines


def _host_of(url: str) -> str:
    parsed = urlparse(url if "//" in url else f"https://{url}")
    return parsed.netloc.lower().removeprefix("www.")


class LocalCorpusProvider:
    name = "local_corpus"

    def __init__(self, corpus_dir: str):
        self.corpus_dir = corpus_dir

    def load(self, company: str, website: str, company_id: str = "") -> EvidenceStore:
        return EvidenceStore.from_dir(f"{self.corpus_dir}/{slug(company)}")


class DakiniCrawlerProvider:
    name = "dakini_crawler"

    def __init__(
        self,
        db_path: str = DATABASE_PATH,
        max_pages: int = 5,
        crawl_fn: Callable[..., dict[str, Any]] | None = None,
    ):
        self.db_path = db_path
        self.max_pages = max_pages
        self.crawl_fn = crawl_fn or crawl_website

    def load(self, company: str, website: str, company_id: str = "") -> EvidenceStore:
        docs: list[EvidenceDoc] = []
        unavailable: dict[str, str] = {}
        now = datetime.now(timezone.utc)
        target_host = _host_of(website)

        # 1. Resolve Dakini DB company record & stored evidence (if present)
        db_company: dict[str, Any] | None = None
        db_evidence: list[dict[str, Any]] = []
        try:
            if company_id:
                db_company = get_company_by_id(company_id, db_path=self.db_path)
            if not db_company:
                db_company = find_company_by_website_or_name(
                    website=website,
                    company_name=company,
                    db_path=self.db_path,
                )
            if db_company and db_company.get("company_id"):
                db_evidence = get_company_evidence(db_company["company_id"], db_path=self.db_path)
        except Exception:
            db_company = None
            db_evidence = []

        # 2. Live crawl of the target website via Dakini's SSRF-safe crawler
        target_url = website or (db_company.get("website") if db_company else "")
        crawl_res: dict[str, Any] = {}
        if target_url:
            try:
                crawl_res = self.crawl_fn(target_url, max_pages=self.max_pages)
            except Exception as exc:
                unavailable[target_url] = f"Crawl exception: {exc}"
                crawl_res = {"status": "failed", "error": str(exc), "crawled_pages": []}

        if crawl_res.get("status") not in (None, "completed"):
            unavailable[target_url] = crawl_res.get("error") or f"Crawl status: {crawl_res.get('status')}"

        crawled_pages = crawl_res.get("crawled_pages") or []
        for idx, page in enumerate(crawled_pages, start=1):
            p_url = page.get("url") or target_url
            p_title = page.get("title") or f"{company} ({page.get('page_type', 'page')})"
            p_type = page.get("page_type", "page")
            lines = _clean_text_to_lines(page.get("text") or "")
            if not lines:
                continue
            p_host = _host_of(p_url)
            is_official = bool(target_host and (p_host == target_host or p_host.endswith("." + target_host)))
            docs.append(
                EvidenceDoc(
                    source_id=f"D{idx}",
                    url=p_url,
                    title=f"{p_title} [{p_type}]",
                    publisher=company or p_host or "Official Website",
                    source_type="OFFICIAL" if is_official else "OTHER",
                    published_date=None,
                    retrieved_at=now,
                    retrieval_method=f"Dakini SSRF-safe web crawler ({p_type})",
                    fidelity_note="Text extracted from crawled HTML, meta tags, and JSON-LD via Dakini crawler.",
                    text="\n".join(lines),
                )
            )

        # 3. Include Dakini DB verified record & company_evidence if present
        db_lines: list[str] = []
        if db_company:
            c_name = db_company.get("company_name") or company
            cat = db_company.get("industry_category") or ""
            subcat = db_company.get("industry_subcategory") or ""
            city = db_company.get("city") or ""
            state = db_company.get("state") or ""
            locality = db_company.get("locality") or ""
            loc_type = db_company.get("location_type") or ""
            phone = db_company.get("phone") or ""
            email = db_company.get("email") or ""
            cp = db_company.get("contact_person") or ""
            cr = db_company.get("contact_role") or ""
            c_age = db_company.get("company_age") or ""
            c_size = db_company.get("company_size") or ""
            services = db_company.get("services") or []
            if isinstance(services, str):
                try:
                    services = json.loads(services)
                except Exception:
                    services = [s.strip() for s in services.split(",") if s.strip()]

            if cat:
                sub_part = f" ({subcat})" if subcat else ""
                db_lines.append(f"{c_name} operates in {cat}{sub_part} at {target_url or db_company.get('website', '')}.")
            if city:
                loc_parts = [p for p in (locality, city, state) if p]
                db_lines.append(f"{c_name} has verified {loc_type or 'business'} presence in {', '.join(loc_parts)}.")
            if services:
                db_lines.append(f"{c_name} offers services including {', '.join(str(s) for s in services[:10])}.")
            if phone:
                db_lines.append(f"{c_name} published verified business phone number {phone}.")
            if email:
                db_lines.append(f"{c_name} published verified business email {email}.")
            if cp:
                role_txt = f" ({cr})" if cr else ""
                db_lines.append(f"{cp}{role_txt} is listed as a contact/leader at {c_name}.")
            if c_age and c_age.lower() != "unknown":
                db_lines.append(f"{c_name} company establishment profile: {c_age}.")
            if c_size and c_size.lower() != "unknown":
                db_lines.append(f"{c_name} reported team size: {c_size}.")

        for ev in db_evidence:
            excerpt = re.sub(r"\s+", " ", str(ev.get("evidence_excerpt") or "")).strip()
            if len(excerpt) >= 18 and excerpt not in db_lines:
                db_lines.append(excerpt)

        if db_lines:
            # If live crawl returned official pages, DB1 serves as Dakini AGGREGATOR verification;
            # if live crawl couldn't fetch pages (e.g. offline), DB1 carries cached official crawl evidence.
            has_live_official = any(d.source_type == "OFFICIAL" for d in docs)
            db_url = (db_company.get("website") if db_company else "") or target_url or "https://dakini.local/db"
            docs.append(
                EvidenceDoc(
                    source_id="DB1",
                    url=db_url,
                    title=f"Dakini Discovery Record: {company}",
                    publisher="Dakini Discovery Database",
                    source_type="AGGREGATOR" if has_live_official else "OFFICIAL",
                    published_date=None,
                    retrieved_at=now,
                    retrieval_method="Dakini Master Database & Verification Record",
                    fidelity_note=(
                        "Structured record & excerpts verified during Dakini geographical scrape."
                        if has_live_official
                        else "Cached evidence from prior Dakini crawl of official website (live re-fetch unavailable)."
                    ),
                    text="\n".join(db_lines),
                )
            )

        if not docs:
            err_detail = "; ".join(f"{k}: {v}" for k, v in unavailable.items()) or "no usable pages or cached evidence found"
            raise SourceUnavailable(f"Dakini crawler could not retrieve evidence for {company} ({target_url}): {err_detail}")

        return EvidenceStore(docs, unavailable=unavailable)


class TavilyProvider:
    name = "tavily"

    def __init__(self, api_key: str | None, transport: httpx.BaseTransport | None = None):
        if not api_key:
            raise SourceUnavailable("TAVILY_API_KEY is not set; live web research is unavailable.")
        self.api_key, self.transport = api_key, transport

    def load(self, company: str, website: str, company_id: str = "") -> EvidenceStore:
        host = urlparse(website).netloc.replace("www.", "")
        docs: list[EvidenceDoc] = []
        with httpx.Client(transport=self.transport, timeout=30) as c:
            for i, q in enumerate([f"{company} company products funding", f"{company} leadership executives", f"{company} partnerships customers hiring"]):
                r = c.post("https://api.tavily.com/search", json={"api_key": self.api_key, "query": q, "max_results": 5, "include_raw_content": False})
                if r.status_code != 200:
                    raise SourceUnavailable(f"Tavily returned HTTP {r.status_code}")
                for j, hit in enumerate(r.json().get("results", [])):
                    u = hit["url"]
                    official = urlparse(u).netloc.replace("www.", "").endswith(host)
                    text = "\n".join(s.strip() for s in re.split(r"(?<=[.!?])\s+", hit.get("content", "")) if len(s.strip()) > 20)
                    if not text:
                        continue
                    docs.append(EvidenceDoc(
                        source_id=f"T{i}{j}", url=u, title=hit.get("title", u), publisher=urlparse(u).netloc,
                        source_type="OFFICIAL" if official else "PRESS", published_date=None,
                        retrieved_at=datetime.now(timezone.utc), retrieval_method="Tavily search snippet",
                        fidelity_note="Search-result snippet, not full page text.", text=text))
        if not docs:
            raise SourceUnavailable("Tavily returned no usable results.")
        return EvidenceStore(list({d.url: d for d in docs}.values()))


class AutoResearchProvider:
    name = "auto"

    def __init__(self, settings):
        self.settings = settings

    def load(self, company: str, website: str, company_id: str = "") -> EvidenceStore:
        corpus_path = Path(self.settings.corpus_dir) / slug(company)
        if corpus_path.is_dir() and any(corpus_path.glob("*.json")):
            return LocalCorpusProvider(self.settings.corpus_dir).load(company, website, company_id=company_id)

        dakini_provider = DakiniCrawlerProvider(db_path=self.settings.dakini_db_path)
        try:
            store = dakini_provider.load(company, website, company_id=company_id)
        except SourceUnavailable:
            if self.settings.tavily_api_key:
                return TavilyProvider(self.settings.tavily_api_key).load(company, website, company_id=company_id)
            raise

        # Optionally enrich with Tavily press snippets if key is configured
        if self.settings.tavily_api_key:
            try:
                t_store = TavilyProvider(self.settings.tavily_api_key).load(company, website, company_id=company_id)
                merged = list(store.docs.values())
                existing_urls = {d.url for d in merged}
                for td in t_store.docs.values():
                    if td.url not in existing_urls:
                        merged.append(td)
                        existing_urls.add(td.url)
                store = EvidenceStore(merged, unavailable=store.unavailable)
            except Exception:
                pass
        return store


def get_research_provider(settings, override: str = ""):
    p = (override or settings.research_provider).strip().lower()
    if p == "local_corpus":
        return LocalCorpusProvider(settings.corpus_dir)
    if p == "dakini_crawler":
        return DakiniCrawlerProvider(db_path=getattr(settings, "dakini_db_path", DATABASE_PATH))
    if p == "tavily":
        return TavilyProvider(settings.tavily_api_key)
    if p == "auto":
        return AutoResearchProvider(settings)
    raise SourceUnavailable(f"Unknown research provider: {p}")
