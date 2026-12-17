# Complete System Documentation: Dakini Geographical Lead Scraper + Custom Discovery Engine

> **Document Scope & Accuracy Note:** This documentation was written directly from a full inspection of the current source code, database schema, frontend apps, and test suite. Where older documentation (`README.md`, `.env.example`, or earlier integration notes) mentions removed or unimplemented components—such as BDA approval gates, per-stage AI review agents, OpenStreetMap Overpass, SearXNG, or Overture Maps—this report reflects the **actual current implementation**.

---

## Table of Contents

1. [Introduction – What Is This System?](#1-introduction--what-is-this-system)
2. [Plain-English Glossary of Key Terms](#2-plain-english-glossary-of-key-terms)
3. [What Does the System Actually Do?](#3-what-does-the-system-actually-do)
4. [Complete System Workflow – Step by Step](#4-complete-system-workflow--step-by-step)
5. [System Architecture](#5-system-architecture)
6. [AI Agents and Their Responsibilities](#6-ai-agents-and-their-responsibilities)
7. [Technology Stack and External Services](#7-technology-stack-and-external-services)
8. [Database and Data Flow](#8-database-and-data-flow)
9. [Frontend and User Interface](#9-frontend-and-user-interface)
10. [Project Structure and Important Files](#10-project-structure-and-important-files)
11. [Installation, Configuration and Running the System](#11-installation-configuration-and-running-the-system)
12. [Error Handling, Reliability and Limitations](#12-error-handling-reliability-and-limitations)
13. [Testing and Current Implementation Status](#13-testing-and-current-implementation-status)
14. [Future Improvements](#14-future-improvements)
15. [Final System Summary](#15-final-system-summary)

---

## 1. Introduction – What Is This System?

### What It Is (In Simple Terms)

This system is a **two-in-one B2B (Business-to-Business) lead finding and company research platform**. It helps a sales or business development team answer three practical questions automatically:

1. **"Which companies in a target city and industry exist, and how can we contact them?"**
2. **"Which of those companies are actually a good fit for our services, who runs them, and what proof backs that up?"**
3. **"Who are the clients of a company we found (so we can research those clients as new prospects too)?"**

Instead of a person spending hours searching Google, opening dozens of company websites, copying phone numbers into Excel, guessing whether a company is in Mumbai or another city, and writing a research brief by hand, this software automates that entire research pipeline and stores every piece of proof in one database.

### Why We Built It & What Problem It Solves

B2B sales teams commonly face four problems when building prospect lists:

- **Noisy, outdated lists:** Directory lists often include training institutes, blog articles, closed businesses, or companies located in the wrong city.
- **Missing contact info and no proof:** Spreadsheets rarely record *where* a phone number or address came from, making it hard to trust the data.
- **Surface-level data only:** Knowing a company's phone number does not tell a salesperson *what the company sells*, *who the founder/CEO is*, or *why they might be worth contacting*.
- **Disconnected tools:** Scraping tools, research tools, spreadsheets, and CRM (Customer Relationship Management) systems usually live in separate places, forcing teams to copy-paste data back and forth.

### Who It Is Designed For

- **Sales & Business Development Representatives (SDRs / BDRs / BDAs):** To generate phone-verified, city-specific company lists and read quick research briefs before reaching out.
- **Growth & Marketing Agencies:** To find businesses in specific Indian metros and also discover downstream clients from agency/vendor portfolios using the built-in **Client Finder**.
- **Operations & Data Teams:** To export clean CSV/Excel workbooks or push qualified leads directly into CRM tools (HubSpot, Zoho, or custom webhooks).
- **Developers & Analysts:** To run repeatable campaigns, customize Ideal Customer Profile (ICP) scoring rules, and inspect traceable evidence for every extracted fact.

### How the Two Engines Fit Together

The project combines two tightly integrated engines inside a single FastAPI backend and shared SQLite database (`data/dakini_discovery.db`):

| Engine | Primary Job | Think of It As... | User Interface URL |
|---|---|---|---|
| **1. Dakini Geographical Lead Scraper** (`app/services/`) | **Breadth:** Discovers *many* companies in a chosen city & industry, crawls their websites, verifies their physical city and industry, extracts verified phone/email/services, removes duplicates, and scores basic contact/location readiness (`0–100`). | The **Wide Net** that finds and verifies dozens or hundreds of real local businesses. | `/` (Dakini Dashboard) |
| **2. Custom Discovery Engine (CDE)** (`app/cde/`) | **Depth:** Takes a specific company (either picked from the scraper database or entered manually), runs a **6-stage research pipeline** to extract verified claims, identify decision-makers, score ICP fit (`0–100`), detect conflicting facts, generate a full Markdown research report, optionally find that company's *own clients*, and sync the enriched profile to a CRM. | The **Deep Researcher** that turns raw companies into actionable sales dossiers. | `/cde` (React CDE Workbench) |

**Why combine them?**
On its own, the scraper tells you *"Acme Digital is a real Mumbai digital marketing agency with phone +919820112233."* On its own, the CDE needs target companies and crawled web text to analyze. Combined, they share the same **SSRF-safe web crawler**, **master SQLite database**, **unified prioritization score**, and **CRM export layer**—so a team can scrape a city in the morning, trigger deep CDE research on the top prospects with one click (or automatically), discover their clients, and push the best leads straight to their CRM.

---

## 2. Plain-English Glossary of Key Terms

If you are new to this project or software engineering, here is what the technical words in this document mean:

- **API (Application Programming Interface):** A set of web addresses (URLs like `/api/scrape` or `/api/cde/runs`) that the user interface or other programs call to send instructions to the server and get data back in JSON format.
- **Crawler:** A program that visits a company's website (homepage, `/contact`, `/about`, `/services`, `/case-studies`), reads the HTML pages, and collects the text while obeying safety and politeness rules.
- **Orchestrator:** The "traffic controller" code that coordinates multiple steps in order—deciding what runs first, running tasks in parallel, retrying on failure, and saving results. This system has **two** orchestrators (one for geographical scraping campaigns, one for CDE's 6-stage deep research).
- **Agent:** A specialized software module responsible for one well-defined job (for example, `DecisionMakerAgent` finds executive names and titles; `QualificationAgent` scores ICP fit). **Important:** In this codebase, most agents use deterministic (rule-based) Python logic rather than calling an AI model every time. Section 6 clearly marks which ones call an LLM and which ones do not.
- **LLM (Large Language Model):** An AI model (like Google Gemini, Anthropic Claude, or OpenAI GPT) accessed via an external API to understand messy text and return structured JSON data.
- **Deterministic Logic:** Standard Python rules, keyword lists, and regular expressions (pattern matching) that always produce the exact same output for the same input—fast, free, and predictable.
- **ICP (Ideal Customer Profile):** A checklist and weighted scoring formula describing what an ideal target customer looks like (target industry, geography, required signals, exclusion signals, and scoring weights totaling 100%).
- **Database:** Structured storage on disk (`data/dakini_discovery.db`, using SQLite) where companies, crawled URLs, evidence snippets, research runs, and CRM logs are saved permanently.
- **Evidence:** The exact text quote and source URL proving *why* the system believes a fact (for example, the sentence on `/contact` where a Mumbai street address or CEO name appeared).
- **Webhook:** An automated HTTP POST message sent to another app's URL (such as a CRM or automation tool like Zapier/Make/n8n) to deliver newly discovered leads.
- **SSRF (Server-Side Request Forgery) Protection:** A security guard that stops the web crawler from accidentally accessing private local network addresses (like `localhost`, `127.0.0.1`, `192.168.x.x`, or cloud metadata servers).
- **`robots.txt`:** A standard file website owners place at `https://example.com/robots.txt` telling automated crawlers which pages they are allowed or disallowed to visit.

---

## 3. What Does the System Actually Do?

Below is every major capability implemented in the **current codebase**, explained practically.

### 3.1 Campaign Creation & Configuration
- **What it does:** Lets users configure a target city, state, country (default India), industry category, lead limit, phone-only requirement, multi-locality splitting, optional webhook settings, and optional custom ICP signals/exclusions—plus auto-triggering CDE deep research on the top `N` leads.
- **Why it is needed:** Different sales campaigns target different cities (e.g., Mumbai vs. Bhubaneswar), industries, and qualification criteria.
- **How it works:** Users submit parameters through the Dakini Dashboard (`#scrapeForm`) or API (`POST /api/scrape` for single runs, `POST /api/campaign/start` for multi-locality background campaigns, `POST /api/cde/icps` to save reusable ICP profiles). For any industry name entered, `get_industry_config()` either activates one of 13 predefined industry configs or synthesizes keywords and query templates on the fly.
- **Input:** `ScrapeRequest`, `CampaignStartRequest`, or `CampaignICPCreate`.
- **Output:** Active campaign/run record in `research_runs`, saved ICP in `campaign_icps` (if provided), and live status telemetry.
- **Responsible components:** `app/main.py`, `app/models.py`, `app/config.py`, `app/cde/api.py`, `app/services/persistence.py`.

### 3.2 Geographical & Business Discovery
- **What it does:** Generates localized search queries and discovers candidate company website URLs for a target city and industry.
- **Why it is needed:** Before crawling websites, the system needs a list of real candidate business domains in the target area.
- **How it works:**
  1. `query_generator.py` expands the city into known commercial localities (using a built-in 10-city map: Mumbai, Bengaluru, Delhi, Pune, Hyderabad, Bhubaneswar, Kolkata, Chennai, Ahmedabad, Jaipur) and builds weighted search queries.
  2. `PublicWebDiscoveryGateway` (`app/services/public_web_discovery.py`) collects candidate URLs from five real sources in priority order:
     - **Curated Indian Digital Marketing Seeds** (~250+ real agency domains across 10 cities, used when `include_seeds=True` and the category relates to digital marketing/SEO/branding/media).
     - **Bing HTML Search** (`www.bing.com/search`).
     - **Yahoo India HTML Search** (`in.search.yahoo.com/search`, fallback if Bing returns `< 15` results).
     - **DuckDuckGo HTML & Lite** (fallback if Bing + Yahoo return `< 15` results, protected by a circuit breaker after 4 network failures).
     - **Listicle & Directory Harvester** (fetches up to 15 "Top Agencies" blog/directory pages such as Clutch, GoodFirms, Sortlist, DesignRush, IIDE, Medium, and extracts external agency root domains).
  3. Filters out ~90 non-company domains (social networks, job boards, Wikipedia, directories) and disallowed TLDs (`.edu`, `.gov`, `.ac.in`), normalizing every candidate to its root homepage URL.
- **Input:** City, locality, state, country, industry category, `max_queries`, `max_urls`.
- **Output:** Deduplicated candidate URLs stored in `discovered_urls` and queued in `crawl_frontier`.
- **Responsible components:** `app/services/query_generator.py`, `app/services/public_web_discovery.py`, `app/services/url_frontier.py`.

### 3.3 Safe Web Crawling & Politeness
- **What it does:** Visits candidate company websites in parallel and extracts clean text, metadata, JSON-LD structured data, and internal subpages (`/contact`, `/about`, `/services`, `/case-studies`).
- **Why it is needed:** Search snippets rarely contain full phone numbers, street addresses, service lists, or leadership names; visiting the official website provides primary-source proof.
- **How it works:** `crawl_website()` in `app/services/crawler.py` enforces SSRF protection (`is_safe_public_url`), checks cached/live `robots.txt` (`check_crawl_permission`, RFC 9309 fail-open on HTTP 4xx/5xx), applies per-domain delay (`apply_domain_politeness`), detects CAPTCHAs/HTTP 401/403/429 blocks, and performs a shallow Breadth-First Search (default up to 3 pages per domain, depth 1; up to 5 pages for CDE; up to 15 pages for Client Discovery) prioritizing `/contact` (or `/case-studies` during Client Discovery). Includes automatic SSL fallback and `www.` toggling.
- **Input:** Candidate root URL, `max_pages`, `priority_types`.
- **Output:** Structured crawl dictionary with `crawled_pages` (URL, `page_type`, title, rich text, BeautifulSoup DOM), `combined_text`, and crawl status (`completed`, `blocked`, `failed`).
- **Responsible components:** `app/services/crawler.py`, `app/services/crawl_policy.py`.

### 3.4 Industry Classification & Location Verification
- **What it does:** Verifies that a crawled website actually belongs to the requested industry and actually operates in the requested city (distinguishing headquarters, branch office, and service area).
- **Why it is needed:** Eliminates false positives like digital marketing *training institutes* or agencies located in a different city that merely mention Mumbai in a blog post.
- **How it works:**
  - **Industry (`industry_classifier.py`):** Rejects pages whose titles match exclusion terms (e.g., `course`, `training institute`, `syllabus`) or show `"course"` + `"fees"`. Matches service terms, keywords, and core industry markers, then assigns a subcategory and confidence score.
  - **Location (`location_verifier.py`):** Checks `/contact`, `/about`, and `/locations` pages first for the city name, known localities, 6-digit Indian PIN code prefixes, and STD landline area codes. Ignores snippets containing a PIN code belonging to a different city. Classifies presence as `headquarters`, `branch`, `service_area`, or `unverified`, capturing the exact address excerpt as evidence.
- **Input:** Crawled website payload, target category, target city/state.
- **Output:** Industry match result (`is_match`, `industry_subcategory`, `confidence`, evidence) and location verification result (`verified`, `location_type`, `locality`, evidence).
- **Responsible components:** `app/services/industry_classifier.py`, `app/services/location_verifier.py`.

### 3.5 Company Information Extraction & Optional Gemini AI Enrichment
- **What it does:** Extracts clean company name, phone numbers (mobile/landline/toll-free), business email, contact person & role, company age, company size, and offered services.
- **Why it is needed:** Raw HTML is messy—phone numbers appear in `tel:` links, WhatsApp links (`wa.me`), JSON-LD, or obfuscated text (`info [at] domain [dot] com`), and footer copyright years (`© 2026`) must not be confused with founding years.
- **How it works:** `extract_business_data()` in `app/services/extraction.py`:
  1. If `GEMINI_API_KEY` is configured and valid, sends a compact digest (up to 12,000 chars across up to 5 pages) to the Google Gemini REST API requesting strict JSON matching `ExtractedBusinessProfile`.
  2. Always runs deterministic DOM & regex extractors afterward to fill any fields AI missed (or as the sole extractor when no Gemini key is set), prioritizing `tel:` hrefs, WhatsApp links, JSON-LD `telephone`, `mailto:` links, and `about`/`contact` leadership patterns. Normalizes Indian phones (`+91...` or `1800`/`1860`) and strips copyright-only years.
- **Input:** Crawled website dictionary.
- **Output:** Structured company profile dict plus field-level `evidence_items`.
- **Responsible components:** `app/services/extraction.py`.

### 3.6 Validation, Deduplication & 100-Point Scraper Readiness Scoring
- **What it does:** Validates contact formats, removes duplicate companies across shards and runs, and scores each lead from `0` to `100` on contact & geographic readiness.
- **Why it is needed:** Prevents duplicate entries (e.g., `www.acme.in` vs `acme.in/contact` or formatting variants like `09820112233` vs `+919820112233`) and ranks the most reachable, authentic leads at the top.
- **How it works:**
  - **Validation (`validation.py`):** Checks website domain syntax, Indian phone format (classifying `mobile`, `landline`, `toll_free`, or `none`), and email syntax; clears malformed values into `_raw_phone`/`_raw_email` and assigns `verification_status` (`verified`, `partial`, `unverified`).
  - **Deduplication (`dedupe.py`):** `IndexedDeduplicator` performs O(1) hash lookups in precedence order: `CIN` → canonical domain → last 10 digits of phone → `(normalized_name, city)` → cross-city normalized name, merging complementary fields when duplicates match.
  - **Readiness Scoring (`scoring.py`):** Calibrated 100-point rubric across 4 pillars:
    - **Contact Reachability (max 35):** Mobile `+20` / Landline `+15` / Toll-free `+10`, Email `+10`, Website `+5`.
    - **Geographic Grounding (max 25):** HQ `+15` / Branch `+10` / Service area `+5`, Street address or PIN `+10` / Locality `+5`.
    - **Industry Relevance (max 20):** Core industry match `+12` (or general `+6`), Specialized service catalog `+8` (or basic `+4`).
    - **Business Authority (max 20):** Named decision-maker `+10` (or leadership role `+5`), MCA CIN or known age/size `+5`, 2+ audit proofs `+5` (or 1 proof `+3`).
- **Input:** Extracted company dict + target category.
- **Output:** Validated, deduplicated lead with `lead_quality_score` (0–100) and human-readable `score_reason`.
- **Responsible components:** `app/services/validation.py`, `app/services/dedupe.py`, `app/services/scoring.py`.

### 3.7 Deep Company Research, Decision-Makers, Verification & ICP Qualification (CDE)
- **What it does:** Runs a streamlined **6-stage research pipeline** on a single company (or batch of up to 20 companies) to build an evidence-cited prospect dossier, extract executives, verify facts & flag contradictions, score ICP fit (`0–100`), and compute a **Unified Priority Score**.
- **Why it is needed:** Goes beyond basic contact info to tell sales reps *whether* the prospect fits the ICP, *what opportunities/pain points* exist, *who* to talk to, and *what uncertainties or conflicting facts* remain.
- **How it works:** `Engine` (`app/cde/supervisor.py`) loads an `EvidenceStore` via the configured research provider (`auto`, `dakini_crawler`, `local_corpus`, or `tavily`), then executes 6 sequential stages via LangGraph:
  1. `DiscoveryAgent` → company identity, products, official-site facts & initial opportunity hypotheses.
  2. `ResearchAgent` → multi-source facts, pain points, opportunities (plus optional LLM synthesis for non-Sarvam targets), unknowns, and risk flags.
  3. `DecisionMakerAgent` → leadership names, titles, relevance (`HIGH`/`MEDIUM`/`LOW`), title-conflict flags, employment quotes (never fabricates personal emails/phones).
  4. `QualificationAgent` → 6-criterion ICP rubric (`industry_fit` 10%, `business_fit` 15%, `technical_fit` 15%, `use_case_fit` 25% capped at `3/5` unless explicit vendor demand exists, `commercial_relevance` 10%, `buy_vs_build_headroom` 25%) → total `0–100` score & tier (`HIGH_PRIORITY`, `MEDIUM_QUALIFIED_WITH_CAVEATS`, `LOW_PRIORITY`, `NOT_QUALIFIED`).
  5. `VerificationAgent` → corroborates every fact across sources, detects unresolved role contradictions & funding staleness, assigns confidence scores (`0.0–0.9`).
  6. `ReportingAgent` → builds a 13-section Markdown Prospect Research Report with inline `[claim_id]` and source links plus recommended next steps.
  - When finished, the run completes directly (`status = "COMPLETED"`)—there are **no blocking approval or review gates**—and syncs score, tier, top decision-maker, conflict count, and Unified Priority (`0.35 * scraper_score + 0.65 * cde_score`, capped at `69.9` / `CONFLICT_CHECK` if source conflicts exist) back to the `companies` table.
- **Input:** Company name, website, optional `company_id`, city, industry, `icp_id`/`icp_profile`, `research_provider`.
- **Output:** Persisted `WorkflowState` in `cde_runs`, event trace in `cde_events` & `trace.jsonl`, structured stage outputs, Markdown report, and updated `companies` record.
- **Responsible components:** `app/cde/supervisor.py`, `app/cde/agents/*`, `app/cde/research_providers.py`, `app/cde/icp.py`, `app/cde/checks.py`, `app/cde/prioritization.py`, `app/cde/store.py`.

### 3.8 Downstream Client Discovery ("Client Finder")
- **What it does:** Crawls a company's `/clients`, `/portfolio`, `/case-studies`, `/testimonials`, and logo sections to discover *who that company's clients are*, then allows one-click contact enrichment and full CDE research on any discovered client.
- **Why it is needed:** If you find a digital marketing agency or B2B vendor, their showcased clients are often warm, high-value prospects actively spending money on growth or technology.
- **How it works:**
  1. `discover_company_clients()` crawls up to 15 pages prioritizing `case_studies` and `about`, extracts deterministic DOM signals (`client_logo`, `portfolio_link`, `testimonial`, `case_study_text`), filters out partner badges (Google Partner, Shopify, AWS, ISO, avatars, social links, UI CTAs, and the company itself), and optionally structures results with an evidence-gated LLM pass (every LLM-returned client name must appear verbatim in the crawled text).
  2. `enrich_discovered_client()` resolves the client's website (via public web search or TLD probing `.com/.co/.in/.ai/.io/.org`), crawls up to 4 pages, extracts & scores contacts, saves the client into `companies`, and optionally chains a full CDE discovery run (`run_cde=True`).
- **Input:** Parent company name, website, `max_pages`, `use_llm`.
- **Output:** Rows in `company_clients` (exportable via `GET /api/cde/clients/export`), plus optional `companies` & `cde_runs` records after enrichment.
- **Responsible components:** `app/cde/client_discovery.py`, `app/cde/api.py`, `frontend/src/components/ClientDiscoveryPanel.tsx`.

### 3.9 Exports, Reporting & Direct CRM Sync
- **What it does:** Generates downloadable CSVs, multi-sheet Microsoft Excel (`.xlsx`) workbooks, Markdown research reports, and pushes leads to external CRMs or webhooks.
- **Why it is needed:** Sales teams work inside Excel, Google Sheets, HubSpot, Zoho, or custom CRMs.
- **How it works:**
  - **CSV & Excel (`exporter.py`, `export_db_to_excel.py`):** Pure Python stdlib OpenXML `.xlsx` writer (no `openpyxl` needed) generating up to 9 sheets (All Discovery Data, Qualified Companies, Leads With Available Phone, Company Evidence, Domain Policies, Research Runs, plus optional Delhi Regional Leads, CDE Research Runs, and Discovered Clients) and 7 standalone CSV files.
  - **CRM Integration (`crm_service.py`, `crm_sync.py`):** Supports HubSpot Batch Companies format, Zoho CRM Leads v2 format, and generic REST/Webhook JSON (with custom headers & field mapping), automatic retries on 429/5xx/timeouts, full audit logging in `crm_export_logs`, auto-sync after single-shard scrapes, and **direct one-click Sync to CRM** from any completed CDE Prospect Brief (`POST /api/cde/runs/{run_id}/sync-crm`).
- **Input:** Qualified leads from SQLite or completed `WorkflowState`, plus `crm_destinations` configs.
- **Output:** `.csv`, `.xlsx`, `.md` files and HTTP POST payloads with audit logs in `crm_export_logs`.
- **Responsible components:** `app/services/exporter.py`, `export_db_to_excel.py`, `app/services/crm_service.py`, `app/cde/crm_sync.py`.

### Capability Status Overview (Honest Current State)

| Capability | Status | Notes |
|---|---|---|
| Single-city & multi-locality geographical scraping | **Implemented** | Relies on live public web (Bing/Yahoo/DDG HTML + listicles) plus hardcoded seeds for 10 Indian cities in Digital Marketing. |
| SSRF-safe crawling, `robots.txt`, extraction, validation, dedupe, 100-pt scoring | **Implemented & Tested** | Core pipeline verified across unit & integration tests. |
| Optional Gemini AI extraction in scraper | **Implemented & Unit-Tested** | Requires valid `GEMINI_API_KEY` and valid `GEMINI_MODEL`; falls back cleanly to regex if unavailable. |
| 6-stage Custom Discovery Engine (streamlined, no approval/review gates) | **Implemented & Tested** | Runs straight through to `COMPLETED`; 5 of 6 agents deterministic, `ResearchAgent` has optional LLM opportunity synthesis. |
| Downstream Client Discovery (Client Finder + Enrichment + CDE chaining) | **Implemented & Tested** | Deterministic DOM extraction + optional evidence-gated LLM structuring + CSV export. |
| Direct CDE CRM Sync & Dakini CRM Adapters (HubSpot, Zoho, Webhook) | **Implemented & Tested** | Direct `POST /api/cde/runs/{run_id}/sync-crm` and `/api/crm/*` verified with mocked HTTP tests. |
| Multi-sheet Excel & CSV exports | **Implemented & Tested** | Pure Python stdlib OpenXML `.xlsx` + UTF-8 BOM CSVs. |
| Standalone CLI Worker (`app/worker.py`) & In-process Daemon (`autonomous_worker.py`) | **Implemented (Partially Integrated)** | Daemon works via `/api/worker/*`; CLI worker processes `/api/runs` queue; checkpoint resume logs stage but restarts from Stage 2. |
| Supabase Cloud Mirroring (`USE_SUPABASE=true`) | **Partially Implemented** | Only mirrors `companies` and `cde_runs` writes (fire-and-forget); all 12 other tables and all live read APIs use SQLite. |
| Webhook Batch Streaming (`webhook_batch_pipeline.py`) | **Implemented with Known Bugs** | Contains `logger.info` argument mismatch, `requests.post` positional bug, and `UnboundLocalError` on invalid URL schemes (see Section 12). |
| BDA Approval Gate & Per-Stage Review Agents | **Intentionally Removed** | Removed to simplify the workflow; legacy DB statuses auto-normalize on read. |
| SearXNG, Overpass OSM, Overture Maps, Wikidata, MCA CSV, Wayback/CommonCrawl | **Not Active in Current Code** | Mentioned in legacy `.env.example` / `README.md` and `searxng/` docker folder, but not called by `app/`. |

---

## 4. Complete System Workflow – Step by Step

### End-to-End Flow Diagram (Actual Implementation)

```mermaid
flowchart TD
    U["User on Dakini Dashboard (/) or API Client"] -->|"1. Configure city, industry, limit, ICP, CDE top-N"| API["FastAPI Backend (app/main.py)"]

    API -->|"Single scrape: POST /api/scrape"| PIPE["pipeline.run_pipeline -> orchestrator.execute_autonomous_run"]
    API -->|"Multi-locality: POST /api/campaign/start"| CAMP["AUTONOMOUS_ENGINE.start_campaign -> execute_multi_locality_campaign"]
    CAMP -->|"Loops locality shards"| PIPE

    PIPE --> QG["2. Query Generator (query_generator.py)"]
    QG --> DISC["3. PublicWebDiscoveryGateway (Seeds + Bing + Yahoo + DDG + Listicles)"]
    DISC --> FRONT["4. SQLite discovered_urls & crawl_frontier"]
    FRONT --> CRAWL["5. Parallel Website Crawler (crawler.py + crawl_policy.py)"]

    CRAWL --> CLASS["6. Industry Classifier & Location Verifier"]
    CLASS -->|"Passes match & city check"| EXT["7. Extractor (Optional Gemini AI + DOM/Regex)"]
    EXT --> VAL["8. Validator, IndexedDeduplicator & 100-pt Readiness Scorer"]
    VAL --> DB[("9. SQLite Master DB (data/dakini_discovery.db)")]

    DB --> EXP["10. CSV / Multi-Sheet Excel Export & Optional Auto-CRM Sync"]
    DB -->|"11. Auto (run_cde_top_n > 0) OR Manual click / POST /api/cde/runs"| CDE["12. CDE Engine (app/cde/supervisor.py - LangGraph)"]

    subgraph CDE_PIPE["Custom Discovery Engine (6 Sequential Stages)"]
        direction LR
        S1["01 Discovery"] --> S2["02 Research (+ Optional LLM)"]
        S2 --> S3["03 Decision Makers"]
        S3 --> S4["04 ICP Qualification"]
        S4 --> S5["05 Verification"]
        S5 --> S6["06 Reporting"]
    end

    CDE --> PROV["Load EvidenceStore (local_corpus / dakini_crawler / tavily / auto)"]
    PROV --> CDE_PIPE
    S6 -->|"Status = COMPLETED"| CDESAVE["13. Save cde_runs, cde_events, trace.jsonl & Sync Unified Priority to companies"]

    CDESAVE --> UI["14. React CDE Workbench (/cde): Prospect Brief, ICP, DMs, Evidence, Trace"]
    UI -->|"Optional: Find Clients"| CF["15. Client Finder (client_discovery.py) -> company_clients -> Enrich & Chain CDE"]
    UI -->|"Direct button: Sync to CRM"| CRM["16. Direct CRM Sync (crm_sync.py -> HubSpot / Zoho / Webhook)"]
```

### Detailed Step-by-Step Journey of Data

**Practical Example:** Imagine a sales manager wants **Digital Marketing** agencies in **Mumbai**, wants verified phone numbers, and wants deep CDE dossiers for the top 3 leads.

#### Step 1: Campaign Creation & Request Handling
- **What happens:** The user selects **Mumbai** and **Digital Marketing** on the Dakini Dashboard (`/`), checks **Phone Required**, checks **Multi-Locality Campaign** (or unchecks it for a single quick scrape), optionally checks **Auto-Run Deep Discovery on Top 3**, and clicks **Start Geographical Scrape**.
- **Component:** `app/static/app.js` → `app/main.py` (`POST /api/campaign/start` or `POST /api/scrape`).
- **Input:** City (`Mumbai`), state (`Maharashtra`), category (`Digital Marketing`), limit (`200`), `phone_required=true`, optional `icp_profile` signals, `run_cde_top_n=3`.
- **Processing:** Calls `reset_city_scrape_state(city, clear_companies=False)` to clear stale frontier locks while preserving existing verified companies. Saves custom `icp_profile` to `campaign_icps` if provided.
- **Output / Next:** Routes either to `AUTONOMOUS_ENGINE.start_campaign()` (background thread with 1-second UI polling) or synchronously to `pipeline.run_pipeline()`.

#### Step 2: Locality Sharding & Query Generation
- **What happens:** If running a multi-locality campaign, Mumbai is broken into commercial hubs from `CITY_LOCALITIES_MAP` (e.g., Andheri, Bandra, Lower Parel, BKC, Malad, Powai, Goregaon, Worli, etc.). Each shard calls `generate_discovery_queries()`.
- **Component:** `app/services/orchestrator.py` + `app/services/query_generator.py`.
- **Input:** City, locality, state, country, category config from `get_industry_config()`.
- **Processing:** Synthesizes 4 to 8 weighted search queries per shard (e.g., `"digital marketing agency in Andheri Mumbai"`, `"SEO agency in Andheri Mumbai"`, `"performance marketing company in Mumbai"`).
- **Output / Next:** List of weighted query objects; checkpoint `"queries_generated"` saved to `research_checkpoints`; passed to discovery gateway.

#### Step 3: Public-Web URL Discovery
- **What happens:** The system searches the public web and seed registry to collect candidate company homepages.
- **Component:** `PublicWebDiscoveryGateway.run_discovery()` (`app/services/public_web_discovery.py`).
- **Input:** Weighted queries, `max_urls`, `include_seeds` (true on shard 0), `exclude_domains` (domains already seen in earlier shards).
- **Processing:** Loads matching city seeds (if Digital Marketing), queries Bing HTML, falls back to Yahoo India and DuckDuckGo if `< 15` results, harvests outbound corporate links from any "Top Agencies" listicle pages found, removes blocklisted social/directory/academic domains, and normalizes every URL to its root homepage (`https://www.acmedigital.in`).
- **Output / Next:** Deduplicated candidate URLs inserted into `discovered_urls` and prioritized in `crawl_frontier` via `UrlFrontier.add_urls_batch()`.

#### Step 4: Parallel Safe Website Crawling
- **What happens:** Up to 32 worker threads (`ThreadPoolExecutor`) crawl candidate websites simultaneously.
- **Component:** `app/services/orchestrator.py` → `crawl_website()` (`app/services/crawler.py`) + `app/services/crawl_policy.py`.
- **Input:** Batch of candidate root URLs from `crawl_frontier`.
- **Processing:** For each domain, verifies SSRF safety, checks `robots.txt` (cached in `domain_policy`), enforces politeness delay, fetches the homepage plus up to 2 high-value internal links (prioritizing `/contact`, `/about`, `/services`), and builds rich page text from HTML body, meta tags, Google Maps iframes, and JSON-LD scripts.
- **Output / Next:** Per-site crawl dictionary (`crawled_pages`, `combined_text`, `status`); immediately handed to `_process_crawled_website()` as each thread finishes.

#### Step 5: Industry Classification & Physical Location Verification
- **What happens:** Each crawled site is checked to ensure it is genuinely a Digital Marketing business operating in Mumbai.
- **Component:** `classify_industry()` (`app/services/industry_classifier.py`) & `verify_location()` (`app/services/location_verifier.py`).
- **Input:** Crawled website data, target category, target city.
- **Processing:** Rejects courses/training institutes and off-industry sites. Inspects `/contact` and `/about` pages for Mumbai localities, PIN prefixes (`400xxx`), STD code (`022`), and HQ/branch/address keywords while rejecting mismatched-city PIN codes.
- **Output / Next:** Classified subcategory + verified `location_type` (`headquarters`, `branch`, or `service_area`) + evidence excerpts. Non-matching sites are marked unqualified (still visible in Discovery Candidates export).

#### Step 6: Contact & Company Profile Extraction
- **What happens:** Extracts structured business fields from the crawled pages.
- **Component:** `extract_business_data()` (`app/services/extraction.py`).
- **Input:** Crawled pages and BeautifulSoup DOM.
- **Processing:** If `GEMINI_API_KEY` is valid, runs Gemini JSON extraction first; then runs deterministic DOM & regex extractors (`tel:`, WhatsApp `wa.me`, JSON-LD `telephone`, `mailto:`, obfuscated email decoder, leadership/age/size patterns) to populate any remaining fields and record source quotes.
- **Output / Next:** Extracted company record + `evidence_items` passed to validation and scoring.

#### Step 7: Validation, Deduplication, 100-Point Scoring & Persistence
- **What happens:** Contact formats are validated, duplicates are merged, each lead receives a `0–100` readiness score, and qualifying leads are saved to SQLite.
- **Component:** `validate_lead()`, `score_lead()`, `IndexedDeduplicator`, `persistence.save_companies_batch()`, `persistence.link_campaign_companies()`.
- **Input:** Extracted lead dictionaries.
- **Processing:** Cleans invalid phones/emails, scores across the 4 readiness pillars (Contact 35 + Geo 25 + Industry 20 + Authority 20), filters to phone-verified if `phone_required=True`, deduplicates by CIN/domain/phone/name+city, and performs a non-destructive SQLite upsert into `companies`, `company_evidence`, and `campaign_companies` (mirroring `companies` to Supabase if `USE_SUPABASE=true`).
- **Output / Next:** Ranked leads saved in `data/dakini_discovery.db`; 3 CSVs written to `data/`; master Excel regenerated (on campaigns); optional background auto-CRM sync triggered (on single-shard runs).

#### Step 8: Handoff to the Custom Discovery Engine (CDE)
- **What happens:** Either automatically (`trigger_cde_for_top_leads()` when `run_cde_top_n > 0`) or manually when a user clicks **🧠 Deep Discovery** in the Dakini table or launches a run on `/cde`, a CDE run starts for a target company.
- **Component:** `app/main.py` (`trigger_cde_for_top_leads`) or `POST /api/cde/runs` → `Engine.start()` (`app/cde/supervisor.py`).
- **Input:** `company`, `website`, `company_id`, `city`, `industry`, optional `icp_id`/`icp_profile`, `research_provider`, `async_mode`, `force_refresh`.
- **Processing:** Computes an `icp_hash`. Unless `force_refresh=True`, checks `Store.find_latest_run()` to reuse any existing non-`FAILED` run for the same company + ICP + tenant (preventing duplicate research). Otherwise creates a `WorkflowState` and loads an `EvidenceStore`:
  - `auto` checks `data/evidence/<slug>/` first (used for bundled offline demos like Sarvam AI), otherwise runs `DakiniCrawlerProvider` (live crawl of up to 5 pages as `D1..D5` + cached Dakini DB record & evidence as `DB1`), optionally enriched with `TavilyProvider` press snippets if `TAVILY_API_KEY` is configured.
- **Output / Next:** Populated `EvidenceStore` handed to the 6-stage LangGraph state machine.

#### Step 9: 6-Stage CDE Deep Research Pipeline
- **What happens:** The LangGraph supervisor runs all 6 stages sequentially in `Engine`:
  1. **Discovery (`DiscoveryAgent`)**: Extracts company profile, products/offerings, and official-site claims.
  2. **Research (`ResearchAgent`)**: Extracts multi-source claims, inferred opportunities & pain points (optionally adding 1–2 LLM-synthesized opportunities if `CDE_LLM_PROVIDER` is configured), unknowns, and risk/conflict flags.
  3. **Decision Makers (`DecisionMakerAgent`)**: Extracts verified executive names, titles, relevance (`HIGH`/`MEDIUM`/`LOW`), and flags title conflicts without fabricating emails/phones.
  4. **Qualification (`QualificationAgent`)**: Scores the 6 weighted ICP criteria (`0–5` each → `0–100` total), applies the `use_case_fit` demand cap (`<= 3/5` unless explicit RFP/procurement evidence exists), and assigns a tier.
  5. **Verification (`VerificationAgent`)**: Cross-checks every fact claim across documents, surfaces unresolved role/funding conflicts, and runs critical-fact checks.
  6. **Reporting (`ReportingAgent`)**: Renders the 13-section Markdown Prospect Research Report with inline citations and next steps.
- **Component:** `app/cde/supervisor.py` + `app/cde/agents/*`.
- **Output / Next:** Marks `wf.status = "COMPLETED"`, saves full state to `cde_runs` (and Supabase if enabled), writes chronological events to `cde_events` and `data/cde_runs/<run_id>/trace.jsonl`, and calls `_sync_company_link(wf)`.

#### Step 10: Unified Prioritization Sync Back to Master DB
- **What happens:** CDE writes its findings back onto the company's row in Dakini's `companies` table.
- **Component:** `Engine._sync_company_link()` → `persistence.update_company_cde_status()` → `compute_unified_priority()` (`app/cde/prioritization.py`).
- **Processing:** Combines the scraper's `lead_quality_score` (35%) and CDE's `cde_score` (65%):
  $$\text{Unified Priority Score} = 0.35 \times \text{Scraper Score} + 0.65 \times \text{CDE Score}$$
  - Caps the score at `69.9` (`CONFLICT_CHECK`) if unresolved source conflicts exist.
  - Otherwise assigns `P1_IMMEDIATE` (composite `>= 70`, CDE `>= 65`, scraper `>= 55`), `P2_PROMISING` (`>= 50`), or `P3_NURTURE` (`< 50`).
  - Also writes top decision-maker (`contact_person`, `contact_role`), `cde_run_id`, `cde_score`, `cde_tier`, and `bda_status = "COMPLETED"` onto `companies`.
- **Output / Next:** Both the Dakini Dashboard (`/`) and the React CDE Workbench (`/cde`) immediately reflect the unified score, priority band, and full dossier.

#### Step 11: Downstream Client Discovery & Direct CRM Sync
- **What happens:** From either UI, the user can:
  - Click **Find Clients** to crawl the company's portfolio/case-study/testimonial pages (`client_discovery.py`), save discovered clients to `company_clients`, export them to CSV, enrich their contacts into `companies`, and chain a brand-new CDE research run on any client.
  - Click **Sync to CRM** right on the **Prospect Brief** tab (`POST /api/cde/runs/{run_id}/sync-crm`), which formats the enriched lead + report summary via `crm_sync.py` and pushes it directly to registered CRM webhooks/HubSpot/Zoho destinations.

---

## 5. System Architecture

### Architecture Diagram

```mermaid
flowchart TB
    subgraph FE["Frontend Layer (Browser)"]
        UI1["Dakini Scraper UI (/)\nHTML5 + Vanilla JS + CSS\n(app/static/*)"]
        UI2["CDE Workbench SPA (/cde)\nReact 19 + TypeScript + Tailwind v4\n(frontend/dist/*)"]
    end

    subgraph API_LAYER["FastAPI Application (app/main.py on Uvicorn)"]
        R_MAIN["Scraper, Campaign, Export & CRM Routes\n(/api/scrape, /api/campaign/*, /api/data/*, /api/crm/*, /api/export/*)"]
        R_CDE["CDE & Client Finder Router\n(/api/cde/* via app/cde/api.py)"]
    end

    subgraph ORCH_MAIN["Scraper Orchestration Layer"]
        AUTO["In-Process Daemon & Campaign Runner\n(app/services/autonomous_worker.py)"]
        CLIW["Standalone Polling CLI Worker\n(app/worker.py)"]
        ORCH["Scraper Orchestrator\n(app/services/orchestrator.py)"]
    end

    subgraph SCRAPER_SVC["Geographical Scraper Services (app/services/)"]
        S_DISC["Discovery\nquery_generator + public_web_discovery + url_frontier"]
        S_CRAWL["Crawling & Safety\ncrawler + crawl_policy (SSRF, robots.txt)"]
        S_EXT["Extraction & Qualification\nextraction (+ Gemini) + industry_classifier\nlocation_verifier + validation + dedupe + scoring"]
        S_OUT["Exports & CRM\nexporter + export_db_to_excel + crm_service"]
    end

    subgraph CDE_LAYER["Custom Discovery Engine (app/cde/)"]
        SUP["CDE LangGraph Supervisor\n(supervisor.py: supervisor <-> work)"]
        RPROV["Research Providers\n(auto / dakini_crawler / local_corpus / tavily)"]
        AGENTS["6 Sequential Stage Agents\nDiscovery -> Research -> DecisionMakers\n-> Qualification -> Verification -> Reporting"]
        CFIND["Client Discovery Service\n(client_discovery.py)"]
        CSYNC["Direct CRM Sync & Metrics\n(crm_sync.py + metrics.py + prioritization.py)"]
    end

    subgraph DATA_LAYER["Persistence & External Services"]
        SQLITE[("SQLite Master DB (WAL)\ndata/dakini_discovery.db\n(14 Tables)")]
        FILES["Local Artifacts\ndata/*.csv, *.xlsx\ndata/cde_runs/<id>/trace.jsonl"]
        EXT_WEB["Public Web & Search\nBing / Yahoo / DDG / Target Sites"]
        EXT_AI["Optional AI & Search APIs\nGemini / Anthropic / OpenAI / Tavily"]
        EXT_CRM["External CRMs & Cloud\nHubSpot / Zoho / Webhooks / Optional Supabase"]
    end

    UI1 <-->|"REST JSON + Polling"| R_MAIN
    UI1 -->|"Links & Launch"| R_CDE
    UI2 <-->|"REST JSON + 2s Polling"| R_CDE

    R_MAIN --> AUTO
    R_MAIN --> ORCH
    R_MAIN --> S_OUT
    AUTO --> ORCH
    CLIW --> ORCH

    ORCH --> S_DISC --> EXT_WEB
    ORCH --> S_CRAWL --> EXT_WEB
    ORCH --> S_EXT --> EXT_AI
    ORCH --> SQLITE
    ORCH --> S_OUT --> FILES
    S_OUT --> EXT_CRM

    R_MAIN -.->|"trigger_cde_for_top_leads"| SUP
    R_CDE --> SUP
    R_CDE --> CFIND
    R_CDE --> CSYNC

    SUP --> RPROV
    RPROV -->|"Reuses SSRF-safe crawler"| S_CRAWL
    RPROV --> SQLITE
    RPROV --> EXT_AI
    SUP --> AGENTS --> EXT_AI
    SUP --> SQLITE
    SUP --> FILES

    CFIND --> S_CRAWL
    CFIND --> EXT_AI
    CFIND --> SQLITE
    CFIND -.->|"Optional run_cde=True"| SUP
    CSYNC --> S_OUT
    SQLITE -.->|"Partial Write Mirror\n(companies + cde_runs)"| EXT_CRM
```

### Component Responsibilities

| Layer | Key Modules | Responsibility |
|---|---|---|
| **Frontend (Scraper)** | `app/static/index.html`, `app.js`, `styles.css` | Campaign launcher, location-scoped metrics, live progress tracker, CRM destination manager, dataset tables, and deep-discovery bridge to `/cde`. |
| **Frontend (CDE)** | `frontend/src/App.tsx`, `api.ts`, `components/*` | React 19 SPA compiled to `frontend/dist/` and served by FastAPI at `/cde`. Displays runs, Prospect Briefs, direct CRM sync, Client Finder, ICP breakdown, Decision Makers, Evidence, and Pipeline Trace. |
| **API Layer** | `app/main.py`, `app/cde/api.py`, `app/models.py` | Exposes ~37 Dakini routes (`/api/*`) + 21 CDE routes (`/api/cde/*`), validates inputs via Pydantic, serves both UIs, and wraps cancellation middleware. |
| **Main Scraper Orchestration** | `orchestrator.py`, `autonomous_worker.py`, `worker.py` | Coordinates city/locality discovery, manages 32-thread parallel crawling, progressive DB streaming, stop events, checkpoints, and background campaign threads. |
| **CDE Internal Orchestration** | `app/cde/supervisor.py` | Runs a 2-node LangGraph state machine (`supervisor` ↔ `work`) through the 6 fixed research stages, handles schema validation and per-stage retries, tracks LLM token usage, and runs a 2-worker `ThreadPoolExecutor` for async CDE runs. |
| **Crawling & Extraction** | `crawler.py`, `crawl_policy.py`, `extraction.py`, `industry_classifier.py`, `location_verifier.py` | Safely fetches web pages (SSRF + `robots.txt`), filters industry/city, and extracts structured business data (Gemini AI + regex). Reused by both the scraper and CDE. |
| **Persistence Layer** | `persistence.py`, `app/cde/store.py`, `supabase_client.py` | Manages all 14 SQLite tables (WAL mode + `RLock` + SQLAlchemy for CDE tables), trace JSONL files, and optional write-mirroring of 2 tables to Supabase. |
| **Exports & CRM** | `exporter.py`, `export_db_to_excel.py`, `crm_service.py`, `app/cde/crm_sync.py` | Produces zero-dependency `.xlsx` and `.csv` exports and dispatches formatted lead payloads to HubSpot, Zoho, or generic REST webhooks with audit logging. |

### Two Orchestrators: How They Differ

A common point of confusion for new developers is why the system has **two** orchestrators:

1. **Main Scraper Orchestrator (`app/services/orchestrator.py`):** Built for **high-throughput breadth**. Uses plain Python functions + `ThreadPoolExecutor` (up to 32 concurrent website crawls) to discover, crawl, filter, deduplicate, and score *hundreds of websites* across multiple city localities.
2. **CDE Supervisor (`app/cde/supervisor.py`):** Built for **deep, stateful, single-company research**. Uses **LangGraph** (`StateGraph`) + SQLAlchemy state persistence to step *one company* through 6 structured stages where each stage reads the validated JSON outputs of earlier stages (`AgentContext.prior`), records per-stage latency and errors, and logs every event to `cde_events` and `trace.jsonl`.

---

## 6. AI Agents and Their Responsibilities

### Important Honesty Note: What Actually Uses AI vs. Deterministic Code?

In this system, the word **"Agent"** is used for modular stage workers inside `app/cde/agents/`. However, **most of the system is deterministic Python code** (regex, keyword matching, rubric arithmetic, and template generation) for speed, zero cost, and strict grounding against retrieved quotes.

**Only 3 places in the entire codebase make actual external LLM API calls:**
1. **Scraper AI Extractor** (`_extract_with_ai` in `app/services/extraction.py`) → Calls **Google Gemini** REST API when `GEMINI_API_KEY` is configured.
2. **CDE `ResearchAgent`** (`_llm_synthesize_opportunities` in `app/cde/agents/research.py`) → Optionally calls **Gemini / Anthropic / OpenAI** (`CDE_LLM_PROVIDER`) on non-Sarvam targets to synthesize up to 2 extra hedged B2B opportunities grounded in existing `FACT` claim IDs.
3. **CDE Downstream Client Discovery** (`_llm_extract_clients` in `app/cde/client_discovery.py`) → Optionally calls the configured CDE LLM (`use_llm=True`) to extract structured client relationships from crawled portfolio/case-study digests, with strict anti-hallucination verification.

Everything else—including `DiscoveryAgent`, `DecisionMakerAgent`, `QualificationAgent`, `VerificationAgent`, `ReportingAgent`, industry classification, location verification, and 100-point scoring—runs **100% deterministically with zero LLM calls**.

### Complete Agent & AI Component Inventory

| Component / Class | Stage / File | Execution Type | Input | Processing | Output | Consumed By |
|---|---|---|---|---|---|---|
| **Scraper AI Extractor** (`_extract_with_ai`) | Scraper Stage 7 (`app/services/extraction.py`) | **Actual LLM API** (Gemini REST) + Deterministic Regex fallback | Up to 5 crawled pages (<=12,000 chars) + `tel:`/`mailto:`/WhatsApp links | Prompts Gemini (`temperature=0.0`, JSON mode) for company name, phone, email, age, size, leadership, services. Falls back to DOM/regex for any missing fields or API errors. | `ExtractedBusinessProfile` merged into lead dict | `validation.py`, `scoring.py`, `orchestrator.py` |
| **`DiscoveryAgent`** (`company_discovery_agent`) | CDE Stage 1 (`app/cde/agents/discovery.py`) | **100% Deterministic** | `ctx.store` restricted to `OFFICIAL` domain docs + ICP profile | Runs `build_pool` & `select` over official pages; derives industry, business model, verbatim product names, official-site `FACT` claims, and initial opportunity rules (`OPP-*`). | `DiscoveryOutput` | `QualificationAgent`, `VerificationAgent`, `ReportingAgent`, `metrics.py` |
| **`ResearchAgent`** (`company_research_agent`) | CDE Stage 2 (`app/cde/agents/research.py`) | **Deterministic + Optional LLM API** (non-Sarvam only) | Full `ctx.store` (official + `DB1` + optional Tavily press) + ICP profile + `ctx.llm` | Extracts multi-source `FACT` claims across topics; fires `SignalRule`s for opportunities & pain points; flags conflicts, self-reported claims, stale sources (`>365d`), exclusion signals. If LLM configured on non-Sarvam target, calls `llm.structured()` for up to 2 extra hedged opportunities (`OPP-LLM1..2`) citing existing claim IDs. | `ResearchOutput` | `QualificationAgent`, `VerificationAgent`, `ReportingAgent`, `metrics.py` |
| **`DecisionMakerAgent`** (`decision_maker_discovery_agent`) | CDE Stage 3 (`app/cde/agents/decision_makers.py`) | **100% Deterministic** | Full `ctx.store`, target company/website | Scans every line with leadership regexes (`Founder`, `CEO`, `CTO`, `Managing Director`, `Director`, Dakini DB contact line). Filters out 105+ non-person tokens, plural job groups, and customer-org executives. Assigns `HIGH`/`MEDIUM`/`LOW` relevance, detects title conflicts, and keeps individual `contact` empty (never guesses personal emails/phones). | `DecisionMakerOutput` | `ReportingAgent`, `supervisor._sync_company_link()`, `crm_sync.py` |
| **`QualificationAgent`** (`lead_qualification_agent`) | CDE Stage 4 (`app/cde/agents/qualification.py`) | **100% Deterministic** | Discovery & Research `claims`, `opportunities`, `flags` + ICP profile | Scores 6 weighted criteria (`0–5` each) against `FACT` claims. Caps `use_case_fit` at `3.0/5.0` unless explicit `VENDOR_DEMAND` (RFP/tender/procure) is evidenced. Computes `total_score = sum(weight * score / 5)` and assigns tier (`HIGH_PRIORITY` >=75, `MEDIUM_QUALIFIED_WITH_CAVEATS` >=55, `LOW_PRIORITY` >=35, else `NOT_QUALIFIED`). | `QualificationOutput` | `ReportingAgent`, `store.py`, `api.py`, `crm_sync.py`, `metrics.py` |
| **`VerificationAgent`** (`information_verification_agent`) | CDE Stage 5 (`app/cde/agents/verification.py`) | **100% Deterministic** | Full `ctx.store` + Discovery & Research claims/opportunities | Runs `all_conflicts()` (CEO/CTO/COO/CFO role contradictions + outdated funding figures). Checks cross-source corroboration (>=50% token overlap + shared anchor). Labels every item (`CONFIRMED`, `SINGLE_SOURCE_OFFICIAL`, `SINGLE_SOURCE_PRESS`, `CONFLICTING`, `POSSIBLY_OUTDATED`, `INFERRED`, `UNVERIFIED`) with fixed confidence (`0.0–0.9`). | `VerificationOutput` | `ReportingAgent`, `supervisor._sync_company_link()`, `metrics.py` |
| **`ReportingAgent`** (`reporting_agent`) | CDE Stage 6 (`app/cde/agents/reporting.py`) | **100% Deterministic** | All 5 prior stage outputs + `ctx.store` | Builds a structured 13-section Markdown Prospect Research Report with deduplicated evidence quotes, `[claim_id]` markers, source URL links, conflicts disclosure, conclusions, and recommended next steps (`NS-1`, `NS-2`, `NS-CRM`). | `ReportOutput` | `/api/cde/runs/{id}/report`, `ReportOverviewTab.tsx`, `crm_sync.py` |
| **Client Discovery Extractor** (`discover_company_clients`) | Client Finder (`app/cde/client_discovery.py`) | **Deterministic DOM + Optional Evidence-Gated LLM** | Crawled pages (up to 15, prioritizing `/case-studies`, `/clients`, `/about`) | Extracts logos, portfolio outbound links, testimonials, and case-study mentions; strips 100+ partner/UI/social noise tokens. When `use_llm=True` and LLM active, sends up to 5 compact page digests to `llm.structured()` and rejects any returned client name not found verbatim in the crawled text. | List of `company_clients` records | `ClientDiscoveryPanel.tsx`, `/api/cde/clients/*`, `enrich_discovered_client()` |

### How Agents Cooperate

Inside `Engine` (`app/cde/supervisor.py`), cooperation works through a **shared typed baton (`AgentContext.prior`)**:
1. When Stage `k` succeeds, `supervisor.py` validates its JSON against `STAGE_SCHEMAS[stage]` (Pydantic) and saves it to `wf.stages[stage].approved_output`.
2. Before running Stage `k+1`, `Engine._ctx(wf)` builds an `AgentContext` whose `prior` dictionary contains all completed earlier stage outputs.
3. Because every stage follows a strict Pydantic contract (`app/cde/schemas.py`), downstream stages like `QualificationAgent`, `VerificationAgent`, and `ReportingAgent` can reliably reference upstream `claim_id`s, `opportunities`, and `conflicts` without fragile string parsing.

*(Note: Previously, the system also ran 6 separate `ReviewAgent` classes, a `FinalActionReviewAgent`, and a BDA HITL `ActionGate`. Those layers were intentionally removed to eliminate blocking `NEEDS_HUMAN_REVIEW` / `AWAITING_BDA` pauses and reduce latency/LLM calls.)*

---

## 7. Technology Stack and External Services

### Active Technologies & External Services

| Technology / Service | Where It Is Used | Purpose | Why It Is Required |
|---|---|---|---|
| **Python 3** (3.10+; tested on 3.14) | Entire backend (`app/`, `run.py`, `export_db_to_excel.py`) | Primary backend programming language | Runs web server, crawler, data processing, and AI orchestration. |
| **FastAPI** (`0.119.0`) & **Uvicorn** (`0.38.0`) | `app/main.py`, `app/cde/api.py`, `run.py` | Async-capable REST API web framework & ASGI server | Serves all `/api/*` and `/api/cde/*` endpoints plus both frontend UIs. |
| **Pydantic** (`2.12.5`) & **pydantic-settings** | `app/models.py`, `app/cde/schemas.py`, `app/cde/config.py` | Data validation, typed contracts, and `.env` configuration | Guarantees clean request/response payloads and validates every CDE stage output and LLM JSON reply. |
| **Requests** (`2.32.5`) & **HTTPX** (`>=0.27.0`) | `crawler.py`, `public_web_discovery.py`, `crm_service.py`, `app/cde/llm.py`, `research_providers.py` | HTTP clients with connection pooling and retries | Fetches web pages, search results, CRM webhooks, Gemini/Tavily APIs, and Supabase PostgREST. |
| **BeautifulSoup4** (`4.14.2`) | `crawler.py`, `extraction.py`, `public_web_discovery.py`, `client_discovery.py` | HTML & DOM parser | Extracts visible text, `tel:`/`mailto:` links, JSON-LD scripts, client logos, and search result links. |
| **LangGraph** (`>=0.2.0`) & **langchain-core** | `app/cde/supervisor.py` | State-machine orchestration for CDE | Manages the `supervisor ↔ work` 6-stage execution loop and recursion/retry controls. |
| **SQLite 3** (Python stdlib `sqlite3`) | `app/services/persistence.py`, `data/dakini_discovery.db` | Primary embedded relational database (WAL mode) | Zero-setup, single-file master storage for all 14 tables with concurrent read/write support. |
| **SQLAlchemy** (`>=2.0.0`) | `app/cde/store.py` | ORM / DB abstraction for CDE runs & events | Stores `cde_runs` and `cde_events` on SQLite (or external PostgreSQL via `CDE_DATABASE_URL`). |
| **React 19**, **TypeScript 5.8**, **Vite 6**, **Tailwind CSS v4** | `frontend/` (built to `frontend/dist/`) | Modern Single-Page Application (SPA) for CDE Workbench | Powers the interactive `/cde` research dashboard, Client Finder, and Markdown report viewer (`react-markdown`, `remark-gfm`, `lucide-react`). |
| **HTML5 / CSS3 / Vanilla ES6 JS** | `app/static/` (`index.html`, `app.js`, `styles.css`) | Zero-build frontend for Dakini Scraper Dashboard | Provides fast, lightweight UI at `/` for launching scrapes, monitoring campaigns, and managing CRMs. |
| **Bing / Yahoo India / DuckDuckGo Public HTML** | `app/services/public_web_discovery.py` | Free public-web URL discovery | Discovers business websites and listicles without requiring paid search API keys. |
| **Google Gemini API** *(Optional)* | `app/services/extraction.py`, `app/cde/llm.py` | Structured business extraction, CDE opportunity synthesis, and Client Finder structuring | Improves extraction accuracy on unstructured sites (system still works deterministically without it). |
| **Anthropic Claude / OpenAI API** *(Optional)* | `app/cde/llm.py` | Alternative LLM providers for CDE (`CDE_LLM_PROVIDER`) | Lets teams swap Gemini for Claude or GPT-4o in CDE. *(Requires installing `anthropic` or `openai` package separately if chosen.)* |
| **Tavily Search API** *(Optional)* | `app/cde/research_providers.py` | External web/press search for CDE (`TAVILY_API_KEY`) | Adds third-party press snippets to `EvidenceStore` alongside official-site crawls. |
| **HubSpot / Zoho / Custom Webhooks** *(Optional)* | `app/services/crm_service.py`, `app/cde/crm_sync.py` | External CRM lead delivery | Pushes qualified leads and CDE dossiers directly into downstream sales pipelines. |
| **Supabase (PostgreSQL PostgREST)** *(Optional, Partial)* | `app/services/supabase_client.py` | Optional cloud write-mirroring (`USE_SUPABASE=true`) | Mirrors `companies` and `cde_runs` writes to cloud PostgreSQL (see Section 8 for exact scope). |
| **python-dotenv** (`1.2.1`) & **pytest** (`>=8.0.0`) | `app/config.py`, `tests/` | `.env` loading and automated testing | Loads local secrets/settings and runs unit/integration test suites. |

### Installed or Scaffolded Items NOT Actively Used by Runtime

To avoid confusion, these items exist in the repository or `requirements.txt` but are **not invoked** by the active application:
- **`duckdb` & `pandas`** (listed in `requirements.txt`): Not imported anywhere inside `app/`.
- **`searxng/` (`docker-compose.yml`, `.env.example`)**: Docker compose scaffold for SearXNG + Valkey, but `app/` never calls `SEARXNG_URL` and `./core-config/` is absent.
- **Legacy `.env.example` variables**: `OVERPASS_*`, `OVERTURE_*`, `SEARXNG_*`, `SERPAPI_API_KEY`, `WIKIDATA_*`, `MCA_*`, `ALLTHEPLACES_*`, `WAYBACK_*`, and `COMMONCRAWL_*` are not read anywhere in `app/`.
- **OpenStreetMap Nominatim** (`app/services/discovery.py`): Only exists in a legacy adapter unused by runtime (imported only by `tests/test_backend.py`).

---

## 8. Database and Data Flow

### Database Engine & Storage Files

- **Primary Database:** SQLite file at `DATABASE_PATH` (default: `data/dakini_discovery.db`).
  - Configured with `PRAGMA journal_mode = WAL` (Write-Ahead Logging for better read/write concurrency), `PRAGMA synchronous = NORMAL`, `PRAGMA foreign_keys = ON`, `timeout = 30.0`, and a process-level `threading.RLock()` in `app/services/persistence.py`.
  - Automatically initializes and runs idempotent `ALTER TABLE` column migrations when `app/services/persistence.py` is imported.
- **CDE SQLAlchemy Store:** `app/cde/store.py` connects to `CDE_DATABASE_URL` (defaulting to the exact same `data/dakini_discovery.db` SQLite file) and writes `cde_runs` and `cde_events`.
- **Trace Files on Disk:** Every CDE event is also appended to `data/cde_runs/<run_id>/trace.jsonl` for easy offline inspection.

### Database Relationship Diagram (14 Tables)

```mermaid
erDiagram
    companies {
        TEXT company_id PK
        TEXT company_name
        TEXT industry_category
        TEXT city
        TEXT website
        TEXT phone
        TEXT email
        INTEGER lead_quality_score
        TEXT cde_run_id
        TEXT bda_status
        REAL cde_score
        REAL unified_priority_score
        TEXT priority_band
        TEXT tenant_id
    }

    company_evidence {
        INTEGER evidence_id PK
        TEXT company_id FK
        TEXT field_name
        TEXT field_value
        TEXT source_url
        TEXT evidence_excerpt
    }

    campaign_companies {
        INTEGER id PK
        TEXT campaign_id
        TEXT company_id FK
        TEXT run_id
        TEXT icp_id
        TEXT tenant_id
    }

    campaign_icps {
        TEXT icp_id PK
        TEXT campaign_id
        TEXT icp_name
        TEXT industry_category
        TEXT criteria_weights
        TEXT tenant_id
    }

    cde_runs {
        TEXT run_id PK
        TEXT company_id
        TEXT company
        TEXT website
        TEXT campaign_id
        TEXT icp_id
        TEXT icp_hash
        TEXT status
        REAL reported_score
        TEXT state_json
        TEXT tenant_id
    }

    cde_events {
        INTEGER id PK
        TEXT run_id
        DATETIME ts
        TEXT type
        TEXT stage
        TEXT agent
        TEXT payload
    }

    company_clients {
        TEXT client_id PK
        TEXT parent_company_key
        TEXT parent_company_id
        TEXT parent_cde_run_id
        TEXT client_name
        TEXT client_website
        TEXT enrichment_status
        TEXT client_company_id
        TEXT client_cde_run_id
        TEXT tenant_id
    }

    discovered_urls {
        INTEGER url_id PK
        TEXT normalized_url UK
        TEXT domain
        TEXT discovery_query
        TEXT crawl_status
    }

    crawl_frontier {
        INTEGER frontier_id PK
        INTEGER url_id FK
        TEXT url UK
        TEXT domain
        INTEGER priority
        TEXT status
    }

    domain_policy {
        TEXT domain PK
        TEXT robots_status
        TEXT crawl_permission_status
        REAL crawl_delay
    }

    research_runs {
        TEXT run_id PK
        TEXT industry
        TEXT city
        TEXT execution_status
        INTEGER urls_discovered
        INTEGER businesses_validated
    }

    research_checkpoints {
        INTEGER checkpoint_id PK
        TEXT run_id FK
        TEXT stage
        TEXT checkpoint_data
    }

    crm_destinations {
        TEXT destination_id PK
        TEXT customer_name
        TEXT crm_type
        TEXT target_url
        TEXT city_filter
        INTEGER auto_sync
    }

    crm_export_logs {
        INTEGER log_id PK
        TEXT destination_id
        TEXT city
        INTEGER leads_count
        TEXT status
        INTEGER status_code
    }

    companies ||--o{ company_evidence : "has proofs (SQL FK)"
    companies ||--o{ campaign_companies : "linked to campaigns"
    companies ||--o{ cde_runs : "researched by (logical)"
    cde_runs ||--o{ cde_events : "logs trace (logical)"
    campaign_icps ||--o{ cde_runs : "scores with (logical)"
    companies ||--o{ company_clients : "parent or enriched client (logical)"
    cde_runs ||--o{ company_clients : "parent or client run (logical)"
    discovered_urls ||--o| crawl_frontier : "queued in (SQL FK)"
    research_runs ||--o{ research_checkpoints : "checkpoints (SQL FK)"
    crm_destinations ||--o{ crm_export_logs : "audit logs (logical)"
```

### Complete Table Reference (All 14 SQLite Tables)

| # | Table Name | Primary Key | What It Stores | Key Deduplication / Upsert Rule |
|---|---|---|---|---|
| 1 | `companies` | `company_id` | Master canonical B2B lead records (contact info, location, services, readiness score, CDE score/tier, unified priority, `tenant_id`). | Non-destructive upsert in `save_companies_batch()`: matches by normalized domain first, then exact phone; preserves non-empty existing fields and protects existing CDE scores/priority from being overwritten by failed retries or re-scrapes. |
| 2 | `company_evidence` | `evidence_id` | Auditable field-level extraction excerpts & source URLs (FK → `companies` with `ON DELETE CASCADE`). | Deduplicates on `(company_id, field_name, field_value, evidence_excerpt)` before inserting. |
| 3 | `discovered_urls` | `url_id` | Every candidate URL discovered by search queries or seeds (`normalized_url` is `UNIQUE`). | `INSERT OR IGNORE` on `normalized_url`. |
| 4 | `crawl_frontier` | `frontier_id` | Priority crawl queue tracking `pending`/`completed`/`failed`/`blocked`, depth, retries, and errors (`url` is `UNIQUE`). | Upsert on `url` resets status to `pending` on fresh runs. |
| 5 | `domain_policy` | `domain` | Cached `robots.txt` status, crawl permission, and block reason per domain. | Upsert on lowercased `domain`. |
| 6 | `research_runs` | `run_id` | Execution history and queue for scraper runs (industry, city, trigger type, counts, timestamps, status). | `ON CONFLICT(run_id) DO NOTHING`; updated via `update_research_run()`. |
| 7 | `research_checkpoints` | `checkpoint_id` | Stage-level recovery checkpoints per scraper run (FK → `research_runs` with `ON DELETE CASCADE`). | Append-only `INSERT`. |
| 8 | `crm_destinations` | `destination_id` | Saved CRM/webhook endpoints (`crm_type`, URL, API key, city filter, custom headers, field mapping, `auto_sync`). | Upsert on `destination_id`. |
| 9 | `crm_export_logs` | `log_id` | Audit log of every CRM and webhook dispatch (HTTP status, leads count, response/error summary truncated to 1,000 chars). | Append-only `INSERT`. |
| 10 | `cde_runs` | `run_id` | Full CDE workflow state (`state_json`), status (`RUNNING`/`COMPLETED`/`FAILED`), score, tier, `icp_hash`, LLM token & cost telemetry. | SQLAlchemy upsert on `run_id`; duplicate research guard `find_latest_run()` reuses latest non-`FAILED` run matching company/website + `icp_hash` + `tenant_id`. |
| 11 | `cde_events` | `id` | Chronological CDE execution event trace (`RUN_STARTED`, `WORK_STARTED`, `STAGE_COMPLETED`, `RUN_COMPLETED`, `CRM_SYNCED`, etc.). | Append-only via `Store.event()`. |
| 12 | `campaign_icps` | `icp_id` | Reusable custom ICP definitions (target cities, offerings, required/exclusion signals, criteria weights). | Upsert on `icp_id`. |
| 13 | `campaign_companies` | `id` | Many-to-many join linking `campaign_id` to `company_id` (`UNIQUE(campaign_id, company_id)`). | Upsert updates `run_id` and non-empty `locality_matched`/`icp_id`. |
| 14 | `company_clients` | `client_id` | Downstream clients discovered on a company's website (evidence snippet, URL, confidence, enrichment status, linked `client_company_id` & `client_cde_run_id`). | Non-destructive upsert on `(parent_company_key, normalized_client_name)`, keeping `MAX(confidence)` and preserving existing enrichment/contacts. |

### Duplicate Handling Across the System

Duplicate prevention happens at **three layers**:
1. **In-memory during scraping (`IndexedDeduplicator`):** Merges duplicates by CIN → domain → 10-digit phone → `(name, city)` → cross-city name, and drops companies already existing in other cities.
2. **Database persistence (`save_companies_batch` & `save_discovered_clients`):** Non-destructive SQL upserts preserve existing verified data and prevent duplicate company or client rows across campaigns (`campaign_companies` lets two campaigns share one canonical company).
3. **CDE run deduplication (`Store.find_latest_run`):** Re-running CDE on the same company with the same `icp_hash` and `tenant_id` returns the existing non-`FAILED` run instantly unless `force_refresh=True` is set.

### Tenant & Campaign Separation

- **Campaign separation:** Implemented cleanly via `campaign_companies` (many-to-many join), `campaign_icps`, and `cde_runs.campaign_id`. Re-scraping a city never wipes existing canonical `companies` records (`reset_city_scrape_state(..., clear_companies=False)`).
- **Tenant separation:** `tenant_id` (default `'default'`) exists on 5 tables: `companies`, `cde_runs`, `campaign_icps`, `campaign_companies`, and `company_clients`. Filtering works via explicit query/request parameters (`?tenant_id=...`), **not** authentication/JWT enforcement. The remaining 9 tables do not have a `tenant_id` column.

### Supabase Mirroring Reality (`USE_SUPABASE=true`)

- `supabase_schema.sql` defines 12 of the 14 tables (missing `crm_destinations` and `crm_export_logs`).
- At runtime, when `USE_SUPABASE=true`, **only 2 tables are write-mirrored** (fire-and-forget; errors silently swallowed):
  1. `companies` (inside `save_companies_batch()`; note `update_company_cde_status()` does **not** mirror back to Supabase).
  2. `cde_runs` (inside `Store.save()`).
- **All live read endpoints** in `app/main.py` and `app/cde/store.py` still read from **SQLite** (unless `CDE_DATABASE_URL` is separately configured to point SQLAlchemy at PostgreSQL).

---

## 9. Frontend and User Interface

The application provides **two connected web interfaces** served from the same FastAPI server (default `http://127.0.0.1:8000`).

### Screen 1: Dakini Geographical Scraper Dashboard (`/`)

Built in `app/static/index.html`, `app/static/app.js`, and `app/static/styles.css`.

- **Top Header Bar:** Displays app branding, live backend status indicator (`Engine Online` / `Offline`, polled every 15s via `GET /api/health`), and a **🧠 CDE Workbench (N) ↗** button showing the count of completed CDE runs (polled every 20s via `GET /api/cde/runs`) that opens `/cde`.
- **Location Scope Bar:** Shows the currently active city/state (default `Bhubaneswar, Odisha`) with a toggle between **📍 Desired Location View** (scoped to the chosen city) and **🌐 All Metros Aggregate** (entire database).
- **4 Master Metric Cards:** Live counts and one-click download links for:
  1. **Phone Leads** → `GET /api/export/phone-leads`
  2. **Qualified Leads** → `GET /api/export/companies`
  3. **Discovered URLs** → `GET /api/export/discovery`
  4. **Master Workbook** → `GET /api/export/excel` (multi-sheet `.xlsx`)
- **Scrape & Campaign Launcher (`#scrapeForm`):**
  - Inputs for City, State, Category, Lead Limit, Webhook URL, and Batch Size.
  - One-click **Quick City Presets** (8 Indian metros) and **Quick Vertical Presets** (7 industries).
  - Checkboxes for **Phone Required**, **Multi-Locality Campaign** (checked by default), and **Auto-Run Deep Discovery on Top 3** (`run_cde_top_n: 3`), plus optional **Required ICP Signals** and **Exclusion Signals** inputs.
- **Live Campaign Progress Panel:** Appears automatically during multi-locality campaigns. Polls `GET /api/campaign/status` every **1 second** to display current locality shard, progress bar, percentage, accumulated leads, live activity ticker, and a **Stop Campaign** button (`POST /api/campaign/stop`). Refreshes the results table every 3 seconds as leads stream in.
- **CRM & Webhook Integration Panel:** Inline expandable card allowing users to add CRM destinations (`webhook`, `hubspot`, `zoho`, `generic_rest`), run a **🔍 Test Ping** (`POST /api/crm/test`), **🚀 Push Leads to CRM** (`POST /api/crm/export`), delete destinations, and inspect the last 25 **📜 Audit Logs** (`GET /api/crm/logs`).
- **3 Dataset Tabs & Live Search:**
  - `📞 Leads With Phone` (`GET /api/data/phone-leads`)
  - `🎯 Qualified Leads` (`GET /api/data/qualified`)
  - `🌐 Discovery Candidates` (`GET /api/data/discovery`)
  - Each row in the Qualified/Phone table includes click-to-copy phone/email buttons, physical verification evidence, readiness + unified priority badges, and a **Deep Discovery** column with:
    - **🧠 Deep Discovery** (calls `POST /api/cde/runs` in async mode with `dakini_crawler` and opens `/cde?run_id=...`)
    - **Open Discovery Report ↗** (when a CDE run already exists)
    - **🔍 Find Clients** (opens `/cde?mode=clients&company=...&website=...`)

### Screen 2: Customer Discovery Engine Workbench (`/cde`)

Built in React 19 + TypeScript + Tailwind CSS v4 (`frontend/src/*`) and served from `frontend/dist/`.

- **Top Navbar:** `← Dakini Scraper` link back to `/`, live provider status pill (`Research: auto | LLM: none/gemini`), **Refresh**, **Client Finder**, and **+ New Run** buttons.
- **Left Sidebar (`Discovery Runs`):** Lists all CDE runs with company name, ICP score badge, status badge (`Completed`, `Running`, or `Failed`), run ID, and `stages_completed/total_stages`. Auto-polls every **2 seconds** whenever the selected run is `RUNNING`.
- **Mode A – New Run Launcher (`NewRunPanel.tsx`):** Quick-pick chips from scraped Dakini companies (`GET /api/cde/companies`), Company Name & Website form, City/Industry fields, and collapsible **Advanced Options** (custom ICP required/exclusion signals, research provider override, run note, background async mode, force fresh crawl, offline demo presets like `Sarvam AI`, and active ICP scoring weights).
- **Mode B – Standalone Client Finder (`ClientDiscoveryPanel.tsx`):** Pick a scraped company or enter any vendor/agency website, set Max Pages (1–15) and `Use AI structuring`, and click **Discover Clients** (`POST /api/cde/clients/discover`). Displays discovered clients with relationship/evidence badges, proof quotes, source links, and actions to **Enrich Contacts**, **Enrich & Deep Research (CDE)**, **Open CDE Dossier**, **Export Clients CSV**, delete individual false positives, or clear the list.
- **Mode C – Selected Run Workspace (6 Tabs):**
  1. **Prospect Brief (`ReportOverviewTab.tsx`):** 4 summary KPI cards (ICP Fit Score + tier/priority band, Industry & Offerings, Decision Makers count, Evidence & Conflicts count), full Markdown Prospect Research Report, and toolbar buttons for **Sync to CRM** (`POST /api/cde/runs/{run_id}/sync-crm`), **Copy**, and **Download .md**.
  2. **Clients (`ClientDiscoveryPanel.tsx` embedded):** Discovers and lists clients specifically for the currently selected company.
  3. **ICP & Opportunities (`QualificationTab.tsx`):** Detailed 6-criterion ICP rubric cards with scores, weights, `MET`/`PARTIAL`/`UNMET`/`UNKNOWN` badges, rationales, basis claim IDs, Fit Gaps, Uncertainties, Inferred Opportunities, and Inferred Pain Points.
  4. **Decision Makers (`DecisionMakersTab.tsx`):** Executive cards with relevance badges, title-conflict warnings, verbatim employment quotes, source links, unidentified roles, and rejected candidates.
  5. **Evidence (`ClaimsEvidenceTab.tsx`):** Searchable/filterable Verified Claims (`FACT`/`INFERENCE`/`UNKNOWN`), side-by-side Source Conflicts viewer, and raw Evidence Corpus document reader.
  6. **Pipeline Trace (`PipelineStepper.tsx` + `TraceStagesTab.tsx`):** Interactive 6-stage stepper (`01 Discovery` through `06 Reporting`), per-stage execution duration & expandable raw JSON output, Evaluation Metrics (stages completed, task success rate, unsupported claim rate, source coverage, shuffle consistency, LLM calls/cost), and filterable Chronological Event Trace.

### User Action → Backend API Map

| User Action | Screen | Backend Endpoint Called | Internal Result |
|---|---|---|---|
| Start single scrape | `/` | `POST /api/scrape` | Runs `execute_autonomous_run()`, saves to SQLite, exports CSVs, optionally runs CDE on top N leads. |
| Start multi-locality campaign | `/` | `POST /api/campaign/start` | Spawns background daemon thread iterating city localities; polled via `GET /api/campaign/status`. |
| Click `🧠 Deep Discovery` on a lead | `/` | `POST /api/cde/runs` (`async_mode=true`) | Queues 6-stage CDE run on `dakini_crawler` and redirects browser to `/cde?run_id=...`. |
| Launch new CDE run | `/cde` | `POST /api/cde/runs` | Loads `EvidenceStore`, runs 6 LangGraph stages, updates `cde_runs` and `companies`. |
| Click `Re-run Fresh` | `/cde` | `POST /api/cde/runs` (`force_refresh=true`) | Bypasses deduplication cache and creates a fresh run. |
| Click `Sync to CRM` on Prospect Brief | `/cde` | `POST /api/cde/runs/{run_id}/sync-crm` | Formats enriched lead + report summary via `crm_sync.py` and POSTs to active CRM destinations. |
| Click `Discover Clients` | `/cde` | `POST /api/cde/clients/discover` | Crawls portfolio/case-study pages, filters noise, optionally runs LLM structuring, saves to `company_clients`. |
| Click `Enrich & Deep Research (CDE)` | `/cde` | `POST /api/cde/clients/{client_id}/enrich` | Resolves client website, crawls/extracts contacts into `companies`, and runs full 6-stage CDE. |

---

## 10. Project Structure and Important Files

```text
geographical_scraping_system-UI-DB-updates/
├── run.py                          # Main Windows-friendly Uvicorn server launcher
├── export_db_to_excel.py           # Zero-dependency multi-sheet .xlsx & CSV exporter
├── requirements.txt                # Python dependencies (14 packages)
├── .env.example                    # Template environment variables (contains active + legacy vars)
├── supabase_schema.sql             # PostgreSQL schema for optional Supabase mirroring (12 tables)
├── app/
│   ├── config.py                   # Central settings, crawler limits, 13-industry matrix
│   ├── models.py                   # Pydantic request/response models (Scrape, Campaign, CRM, Webhook)
│   ├── main.py                     # FastAPI entry point: Dakini routes, CDE mount, SPA serving
│   ├── worker.py                   # Standalone CLI polling worker for queued /api/runs jobs
│   ├── static/                     # Dakini Scraper UI (index.html, app.js, styles.css)
│   ├── services/                   # Geographical Lead Scraper engine
│   │   ├── orchestrator.py         # Core single-shard & multi-locality campaign orchestrator
│   │   ├── pipeline.py             # Thin wrapper delegating to orchestrator
│   │   ├── autonomous_worker.py    # In-process background campaign runner & continuous daemon
│   │   ├── query_generator.py      # 10-city locality map & weighted query generator
│   │   ├── public_web_discovery.py # Seeds + Bing/Yahoo/DDG HTML + listicle domain harvester
│   │   ├── url_frontier.py         # SQLite-backed priority URL queue & URL normalizer
│   │   ├── crawler.py              # Multi-page resilient HTML/JSON-LD crawler
│   │   ├── crawl_policy.py         # SSRF guard, robots.txt cache, anti-bot & politeness
│   │   ├── industry_classifier.py  # Industry/subcategory matcher & training-course filter
│   │   ├── location_verifier.py    # HQ/branch/service-area verification (PIN/STD/localities)
│   │   ├── extraction.py           # Optional Gemini AI + DOM/regex contact & profile extractor
│   │   ├── validation.py           # Phone/email/website syntax validator & phone_type classifier
│   │   ├── dedupe.py               # IndexedDeduplicator (CIN/domain/phone/name) & record merger
│   │   ├── scoring.py              # Calibrated 4-pillar 100-point readiness scorer
│   │   ├── persistence.py          # SQLite WAL engine, schema migrations, all CRUD/upserts
│   │   ├── supabase_client.py      # Optional PostgREST write-mirror client
│   │   ├── crm_service.py          # HubSpot, Zoho, Webhook formatters, retry sender, auto-sync
│   │   ├── exporter.py             # CSV & single-sheet XLSX writer
│   │   └── webhook_batch_pipeline.py # Batch deduplicating webhook collector (has known bugs)
│   └── cde/                        # Custom Discovery Engine (CDE)
│       ├── config.py               # CDE pydantic-settings (CDE_* env vars)
│       ├── schemas.py              # Typed Pydantic contracts + legacy status normalizers
│       ├── supervisor.py           # 2-node LangGraph 6-stage Engine + async pool + DB sync
│       ├── api.py                  # 21 FastAPI routes mounted at /api/cde
│       ├── store.py                # SQLAlchemy Store (cde_runs, cde_events) + trace.jsonl
│       ├── evidence.py             # EvidenceDoc & EvidenceStore with exact quote matching
│       ├── research_providers.py   # local_corpus, dakini_crawler, tavily, auto providers
│       ├── llm.py                  # Pluggable LLM layer (none, gemini, anthropic, openai)
│       ├── icp.py                  # Sarvam/General/Campaign ICP definitions & signal rules
│       ├── checks.py               # Contradiction, funding staleness & corroboration detectors
│       ├── prioritization.py       # Unified Priority formula (0.35*scraper + 0.65*cde)
│       ├── metrics.py              # Grounded evaluation metrics & shuffle consistency check
│       ├── crm_sync.py             # Direct CRM sync for completed CDE runs
│       ├── client_discovery.py     # Downstream Client Finder + enrichment + CDE chaining
│       └── agents/                 # 6 sequential stage agents + base.py + extract.py
├── frontend/                       # React 19 + TypeScript + Tailwind CDE Workbench
│   ├── package.json, vite.config.ts, index.html
│   ├── src/                        # App.tsx, api.ts, types.ts, components/*
│   └── dist/                       # Production build served by FastAPI at /cde
├── data/                           # Runtime SQLite DB, CSV/XLSX exports, evidence corpora, traces
├── docs/                           # System documentation (including this report)
├── scripts/                        # Maintenance, Supabase migration, diagram & standalone test scripts
└── tests/                          # 17 automated test files (tests/ + tests/cde/)
```

### Legacy / Unused Modules to Be Aware Of
- `app/services/enrichment.py` — Dead legacy module with broken config import (`ENRICHMENT_CONNECT_TIMEOUT`); superseded by `crawler.py` + `extraction.py`.
- `app/services/robots.py` — Legacy robots checker superseded by `crawl_policy.py` (used only by `tests/test_backend.py`).
- `app/services/discovery.py` — Legacy Nominatim adapter superseded by `public_web_discovery.py` (used only by `tests/test_backend.py`).
- `app/services/discovery_catalog.py` — Only `INDIAN_CITIES_DATA` is active (used by `persistence.py`); synthetic candidate generator functions are stubbed/disabled.

---

## 11. Installation, Configuration and Running the System

### Prerequisites
- **Python 3.10+** (verified on Python 3.14 on Windows).
- **Node.js 18+ & npm** (only required if you want to modify or rebuild the React frontend under `frontend/`; pre-built files live in `frontend/dist/`).
- **Internet access** (required for live geographical scraping, website crawling, and optional Gemini/Tavily/CRM APIs; the bundled `Sarvam AI` offline corpus works with zero internet access).

### Step 1: Create Virtual Environment & Install Backend Dependencies

Run from the project root (`geographical_scraping_system-UI-DB-updates/`):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

*(Note: If you plan to use `CDE_LLM_PROVIDER=anthropic` or `CDE_LLM_PROVIDER=openai`, also run `pip install anthropic` or `pip install openai`—they are optional and not pinned in `requirements.txt`.)*

### Step 2: Configure Environment Variables (`.env`)

Copy `.env.example` to `.env` and fill in only the active variables you need:

```powershell
Copy-Item .env.example .env
```

#### Key Active Environment Variables

| Variable | Default | Required? | Purpose |
|---|---|---|---|
| `DATABASE_PATH` | `data/dakini_discovery.db` | No | Path to master SQLite database. |
| `CDE_RESEARCH_PROVIDER` | `auto` (in `app/main.py`) | No | `auto` \| `dakini_crawler` \| `local_corpus` \| `tavily`. |
| `CDE_LLM_PROVIDER` | `none` | No | `none` (deterministic) \| `gemini` \| `anthropic` \| `openai`. |
| `GEMINI_API_KEY` | *(empty)* | Only for AI features | Enables Gemini AI extraction in scraper, CDE opportunity synthesis, and Client Finder AI structuring. |
| `GEMINI_MODEL` / `CDE_GEMINI_MODEL` | `gemini-3.8-flash` | No | Gemini model ID passed to Google Generative Language `v1beta` API. *(Set to a valid Gemini model ID available to your API key, e.g. `gemini-2.0-flash` or `gemini-2.5-flash`, if `gemini-3.8-flash` returns HTTP 404.)* |
| `TAVILY_API_KEY` | *(empty)* | Optional | Adds external web/press snippets to CDE `EvidenceStore`. |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | *(empty)* | Optional | Required only if `CDE_LLM_PROVIDER` is `anthropic` or `openai`. |
| `USE_SUPABASE`, `SUPABASE_URL`, `SUPABASE_KEY` | `false` | Optional | Enables write-mirroring of `companies` and `cde_runs` to Supabase (run `supabase_schema.sql` in Supabase first). |
| `CRAWLER_MAX_PAGES_PER_DOMAIN` | `3` | No | Max pages crawled per site during geographical scrapes. |
| `CRAWLER_MAX_CONCURRENCY` | `24` | No | Crawler concurrency config. |
| `CRAWLER_RESPECT_ROBOTS` / `SSRF_PROTECTED` | `true` / `true` | No | Safety & compliance flags (keep `true` in production). |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | No | Server bind address and port for `run.py`. |

> **What external services are mandatory to run the workflow?**
> - **For offline testing/demos (Sarvam AI corpus):** **None.** Runs 100% locally with `CDE_LLM_PROVIDER=none`.
> - **For live Geographical Scraping + CDE + Client Finder:** **Only outbound internet access.** Zero paid API keys are mandatory—discovery uses public Bing/Yahoo/DDG HTML + seeds, crawling uses `requests`, and extraction/CDE run deterministically.
> - **For AI-enhanced extraction & client structuring:** A valid **`GEMINI_API_KEY`** (with `CDE_LLM_PROVIDER=gemini` for CDE).

### Step 3: Build or Run the React Frontend (`frontend/`)

To rebuild the production bundle served by FastAPI at `/cde`:

```powershell
Set-Location frontend
npm install
npm run build
Set-Location ..
```

For frontend hot-reload development (runs on `http://localhost:5173` and proxies `/api` to `http://127.0.0.1:8000`):

```powershell
Set-Location frontend
npm run dev
```

### Step 4: Start the Backend Server

The database (`data/dakini_discovery.db`) initializes automatically on startup. Start the server using `run.py`:

```powershell
.\.venv\Scripts\python.exe run.py
```

Useful flags for `run.py`:
- `--port 8001` — Run on a different port.
- `--kill` — Automatically terminate an existing Windows process holding port 8000 and restart.
- `--no-reload` — Disable auto-reload for production stability.

*(Optional)* To run the standalone CLI worker that polls runs queued via `POST /api/runs`:

```powershell
.\.venv\Scripts\python.exe -m app.worker
# Or execute a single CLI scrape directly:
.\.venv\Scripts\python.exe -m app.worker --run --city Mumbai --category "Digital Marketing" --limit 25
```

### Step 5: Access the Application & Execute a Test Campaign

1. **Dakini Scraper Dashboard:** Open `http://127.0.0.1:8000/`
   - Select **Mumbai** + **Digital Marketing**, set Limit to `15`, uncheck **Multi-Locality Campaign** for a quick test, and click **Start Geographical Scrape**.
   - Inspect results under **Leads With Phone** / **Qualified Leads**, or click **Download Excel (.xlsx)**.
2. **Custom Discovery Engine Workbench:** Open `http://127.0.0.1:8000/cde`
   - **Offline Instant Test:** Click **+ New Run** → expand **Advanced Options** → click the **Sarvam AI (`sarvam`)** demo preset → click **Research This Company**. All 6 stages will complete in under a second using `data/evidence/sarvam/` and render the full 13-section Prospect Brief.
   - **Live Company Test:** Pick any scraped company from the Quick Pick chips (or enter any company name + official URL) and click **Research This Company**, or click **Client Finder** to extract that company's clients.
3. **Interactive API Docs (Swagger UI):** Open `http://127.0.0.1:8000/docs`.

### Checking Logs & Troubleshooting

- **Server Logs:** Printed directly to the terminal running `run.py` (including `[orchestrator]`, `[campaign]`, and structured JSON CDE logs on stderr).
- **CDE Run Traces:** Stored per run in `data/cde_runs/<run_id>/trace.jsonl` and viewable in the UI under **Pipeline Trace → Event Trace**.
- **CRM Logs:** Viewable in the Dakini Dashboard under **📜 Audit Logs** or via `GET /api/crm/logs`.
- **Common Problems & Fixes:**
  - *Port 8000 already in use:* Run `.\.venv\Scripts\python.exe run.py --kill` or `--port 8001`.
  - *`/cde` returns HTTP 503 ("CDE Workbench frontend is not built yet"):* Run `cd frontend; npm install; npm run build`.
  - *Gemini extraction falls back to regex silently:* Check `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env` (an HTTP 404/401 blacklists the key for the current process).
  - *0 leads found during live scrape:* Search engines occasionally rate-limit or CAPTCHA headless HTML queries, or outbound network/DNS is blocked. Check terminal logs and the **Discovery Candidates** tab for exact failure/block reasons.

---

## 12. Error Handling, Reliability and Limitations

### How the System Handles Failures

| Failure Scenario | Actual Behavior in Code |
|---|---|
| **Search engine failure / throttling** | `PublicWebDiscoveryGateway` cascades Bing → Yahoo India → DuckDuckGo HTML/Lite. DuckDuckGo has a circuit breaker that disables it after 4 timeouts/connection errors. Curated seeds provide a fallback floor for 10 Indian cities in Digital Marketing. |
| **Website SSL / `www.` / timeout errors** | `crawler.py` retries with `verify=False` on `SSLError`, retries toggling `www.`, and uses `urllib3.Retry(total=1)` on HTTP `500/502/503/504` with `(2.5s, 5.0s)` connect/read timeouts. |
| **CAPTCHA / 401 / 403 / 429 blocks** | `detect_anti_bot_or_auth()` marks the crawl status as `blocked`, records the reason in `crawl_frontier`, and skips the site without crashing the run. |
| **`robots.txt` unreachable or missing** | Per RFC 9309, `crawl_policy.py` fails open (`Allow: /`) on HTTP `>=400` or timeouts (2s) and caches the policy in `domain_policy` and memory (1 hour). |
| **Gemini AI / LLM API errors** | In `extraction.py`, any API error or invalid JSON falls back to deterministic regex/DOM extraction (HTTP 400/401/403/404 blacklists the key for the process). In `app/cde/llm.py`, `GeminiProvider` retries transient `429/5xx` errors and tries fallback models; `ResearchAgent` appends `LLM_ENRICHMENT_SKIPPED` and completes deterministically. |
| **Missing information on websites** | Never fabricates contacts or facts. Missing roles, pricing, and topics are explicitly listed in `unknowns` / `missing_information`; leads without phones still qualify unless `phone_required=True`. |
| **CDE stage crash or malformed output** | `Engine` catches all exceptions in `n_work`, validates against `STAGE_SCHEMAS[stage]`, retries up to `default_max_retries=2` (3 total attempts), and if exhausted marks the stage & run `FAILED` with exact `open_issues`. |
| **Offline CDE crawl when company is in DB** | `DakiniCrawlerProvider` automatically falls back to cached `DB1` evidence from `companies` and `company_evidence` if live crawling fails. |
| **Database contention / re-scrape safety** | SQLite WAL mode + `RLock` + 30s timeout prevent `database is locked` errors. Non-destructive upserts ensure re-scraping a city never erases existing companies or completed CDE dossiers, and failed CDE retries never overwrite completed CDE scores. |
| **Interrupted campaigns / CLI worker** | Multi-locality campaigns check a `threading.Event` (`stop_event`) between shards and save progressive batches to SQLite after every shard. `app/worker.py` uses a PID lock file (`data/worker.lock`) with stale-lock detection and marks interrupted runs `partially_completed`. |

### Honest Known Bugs & Limitations (Found During Code Audit)

1. **`webhook_batch_pipeline.py` has active bugs in `dispatch_batch_http()`:**
   - Calls `logger.info` with 3 format specifiers and 4 arguments (causing `TypeError` caught inside the `try:` block), passes both `self.webhook_url` and `clean_url` positionally to `requests.post()`, and raises `UnboundLocalError` on `error_msg` when a non-empty invalid URL scheme (e.g., `ftp://`) is supplied.
2. **`GET /api/download` lacks path-traversal restriction:** `app/main.py` serves `FileResponse(Path(path))` directly without verifying that `path` resides inside `DATA_DIR`.
3. **Checkpoint resumption does not skip completed stages:** `orchestrator.py` reads and logs `get_latest_checkpoint(run_id)`, but still re-executes from Stage 2 onward.
4. **Multi-locality campaign lifecycle gaps:** `execute_multi_locality_campaign()` creates a `research_runs` row at start but never updates its status to `"completed"`, does not trigger `trigger_auto_crm_sync()`, and `POST /api/campaign/start` does not accept `webhook_url`.
5. **`run_pipeline()` drops `icp_id` and `tenant_id`:** During `POST /api/scrape`, `run_pipeline()` does not forward `icp_id` or `tenant_id` to `execute_autonomous_run()` (only `trigger_cde_for_top_leads()` receives them).
6. **HTML search scraping is fragile:** Relying on Bing/Yahoo/DDG public HTML pages means layout changes or IP rate-limiting can reduce discovery volume without warning.
7. **Hardcoded geographic & vertical depth:** Built-in locality maps (`CITY_LOCALITIES_MAP`) and curated agency seeds cover 10 Indian cities; unlisted cities fall back to single-city queries without locality sharding.
8. **Single-process background execution:** Multi-locality campaigns run in an in-process Python thread protected by a single lock (only 1 campaign at a time, lost if server restarts).
9. **No authentication / authorization:** `tenant_id` is passed as a plain query/body parameter; there are no user accounts, login, or API tokens protecting endpoints.
10. **Default `GEMINI_MODEL` value:** `app/config.py` and `app/cde/config.py` default to `"gemini-3.8-flash"` (and fallback `"gemini-3.5-flash-lite"`), which may need to be overridden in `.env` depending on which Gemini model IDs are active on your Google AI Studio account.
11. **Minor code mismatches:** `crawl_policy.py` saves `robots.txt` `crawl_delay` to SQLite but `apply_domain_politeness()` always sleeps fixed `0.05s`; `dedupe.py` inserts cross-city names of length `>=6` while looking up length `>=4`; `app/main.py` `/architecture` expects `BASE_DIR.parent / "docs" / "architecture_diagram.html"` which does not exist at that path.

---

## 13. Testing and Current Implementation Status

### Automated Test Execution Results (Verified Live)

Running `.venv\Scripts\python.exe -m pytest -v` across the entire repository collected **169 test items**:
- **163 PASSED**
- **5 FAILED**
- **1 COLLECTION ERROR**

#### Breakdown by Test Suite

| Test File(s) | Scope | Network / External Dependencies | Current Result |
|---|---|---|---|
| `tests/cde/test_agents_unit.py` (17), `test_metrics.py` (1), `test_providers_api.py` (8), `test_supervisor_state.py` (8) | All 6 CDE working agents (parametrized), metrics, LLM/Tavily mocks, CDE REST API, LangGraph supervisor retries/persistence, legacy status compatibility, zero-outreach check | Offline (bundled `data/evidence/sarvam` corpus + mocks + temp SQLite) | **34 / 34 PASSED** |
| `tests/test_cde_integration.py` (10) | Full Dakini + CDE integration, Gemini mocks, offline DB fallback, direct CRM sync, `/api/scrape` CDE auto-trigger, campaign ICPs, unified priority, async dedupe, tenant isolation, exports | Mocked HTTP/crawl + temp SQLite | **10 / 10 PASSED** |
| `tests/test_client_discovery.py` (4) | Deterministic client discovery & noise filtering, Gemini anti-hallucination, enrichment + CDE chaining, `/api/cde/clients/*` API | Mocked crawl & Gemini + temp SQLite | **4 / 4 PASSED** |
| `scripts/test_critical_plan_suite.py` (18) | Smoke, sanity, memory soak, recovery, checkpoints, CSV/XLSX integrity, scoring, SSRF security, dedupe, edge cases | Mostly offline/mocked | **18 / 18 PASSED** |
| `tests/test_ai_extraction.py` (6), `test_autonomous_system.py` (15), `test_backend.py` (15), `test_campaign_telemetry.py` (3), `test_scoring.py` (10) | Extraction, Gemini fallback, autonomous system, dedupe, validation, scoring, telemetry | Offline / mocked | **49 / 49 PASSED** |
| `tests/test_crm_service.py` (15 + 1 collection error) | CRM SQLite CRUD, HubSpot/Zoho/Webhook formatting, API handlers | Mocked HTTP + temp SQLite | **15 PASSED, 1 ERROR** (`pytest` mistakenly collects imported helper `crm_service.test_crm_connection` as a test function) |
| `tests/test_api.py` (9) | Direct FastAPI handler unit tests | Mocked pipeline | **8 PASSED, 1 FAILED** (`test_architecture_endpoints` → 404 because `BASE_DIR.parent/docs/architecture_diagram.html` is absent) |
| `tests/test_phone_extraction.py` (16) | Indian phone normalization, HTML extraction, DB stats, orchestrator filter | 15 offline + 1 live DB query | **15 PASSED, 1 FAILED** (`test_get_phone_stats` asserts `>=60%` coverage on live local `data/dakini_discovery.db`, currently `30.0%`) |
| `tests/test_autonomous_worker.py` (5) | Daemon & campaign controls + unmocked live Bhubaneswar campaign | **Live network required** | **4 PASSED, 1 FAILED** (`test_execute_multi_locality_campaign` fails offline with DNS errors) |
| `tests/test_webhook_batch_pipeline.py` (8) | Local `HTTPServer` batch deduplication & POST delivery | Localhost HTTP | **6 PASSED, 2 FAILED** (`test_02` payload `event` mismatch & `test_08` `UnboundLocalError` in `webhook_batch_pipeline.py`) |

*(There is also a standalone script `scripts/test_crm_live_e2e.py` designed to be run directly with Python to test live localhost CRM webhook delivery; it is not collected by pytest.)*

### Tested vs. Code-Inspected Only

- **Verified by passing automated tests:** 6-stage CDE pipeline, legacy status migration, direct CDE CRM sync, Client Finder discovery/enrichment/chaining, 100-point scraper scoring, unified prioritization, validation, deduplication, SSRF/robots policy, Gemini mocked extraction, multi-sheet Excel & CSV exports, React SPA production build (`tsc -b && vite build`).
- **Identified in code only (not verified live end-to-end here):** Live external API calls to Google Gemini, Anthropic Claude, OpenAI, Tavily, live HubSpot/Zoho accounts, live Supabase cloud sync, live Bing/Yahoo/DDG scraping over the public internet, and automated browser E2E UI tests (no Playwright/Cypress suite exists).

---

## 14. Future Improvements

*(Everything in this section is a recommendation based on the current implementation—none of these items exist in the codebase today.)*

1. **Fix Confirmed Bugs First:**
   - Repair `dispatch_batch_http()` in `app/services/webhook_batch_pipeline.py` (`logger.info` args, `requests.post` call, `error_msg` variable).
   - Restrict `GET /api/download` strictly to files inside `DATA_DIR` to eliminate path-traversal risk.
   - Forward `icp_id` and `tenant_id` through `pipeline.run_pipeline()`, and update `research_runs` status + `trigger_auto_crm_sync()` at the end of `execute_multi_locality_campaign()`.
   - Remove dead modules (`app/services/enrichment.py`, unused stubs in `discovery_catalog.py`) and clean stale variables out of `.env.example` and `README.md`.
2. **Reliable Search Discovery:** Add official search API adapters (e.g., Brave Search, Serper, or Google Custom Search) alongside public HTML scraping so campaigns do not stall if Bing/Yahoo/DDG throttle or change HTML markup.
3. **True Checkpoint Resume & Durable Job Queue:** Make `orchestrator.py` actually skip completed stages when resuming from `research_checkpoints`, and migrate background campaigns from in-process threads to a persistent queue (e.g., SQLite-backed worker queue or Celery/Redis) so campaigns survive server restarts and support multiple concurrent runs.
4. **Full Supabase / PostgreSQL Sync:** Either switch persistence cleanly to SQLAlchemy/PostgreSQL for both reads and writes, or extend Supabase mirroring to cover all 14 tables (including `update_company_cde_status`, `company_clients`, and `crm_destinations`).
5. **Authentication & Real Multi-Tenancy:** Add API key / JWT user authentication and derive `tenant_id` server-side instead of trusting client query parameters.
6. **Dynamic Geography & Respect `robots.txt` Crawl-Delay:** Replace the hardcoded 10-city `CITY_LOCALITIES_MAP` with dynamic locality lookup, and honor per-domain `crawl_delay` parsed from `robots.txt` inside `apply_domain_politeness()`.
7. **Browser E2E & CI Testing:** Add Playwright tests covering both `/` and `/cde`, isolate DB-dependent tests (`test_phone_extraction.py`) from the live local DB, and mock or mark live-network tests (`test_autonomous_worker.py`) with `@pytest.mark.live`.

---

## 15. Final System Summary

- **What it does:** This unified platform discovers local B2B companies by city and industry, crawls and verifies their websites safely, extracts validated contacts and evidence, runs a streamlined 6-stage deep research & ICP qualification pipeline, discovers downstream clients from company portfolios, and exports or syncs enriched leads directly to CRMs.
- **How the two engines work together:** The **Dakini Geographical Lead Scraper** (`/`) casts a wide net to find, verify, deduplicate, and readiness-score companies across a city; the **Custom Discovery Engine** (`/cde`) dives deep into individual prospects using the same crawler and SQLite database to build cited research briefs, extract decision-makers, score ICP fit, discover their clients, and calculate a combined **Unified Priority Score** (`35%` scraper readiness + `65%` CDE ICP fit).
- **What the final output is:**
  - Verified company records & field-level proof stored in `data/dakini_discovery.db`.
  - Ready-to-share `.csv` and multi-sheet `.xlsx` lead workbooks.
  - 13-section evidence-cited Markdown Prospect Research Reports.
  - Discovered & enriched downstream client lists (`company_clients`).
  - Direct CRM webhook/HubSpot/Zoho dispatches with audit logs.
- **Why it is useful:** It replaces hours of manual web searching, copy-pasting, and prospect research with a fast, traceable, deterministic-first pipeline that works out of the box with zero mandatory paid API keys and scales up optionally with Gemini AI and CRM integrations.
- **Current status:** Core geographical scraping, the streamlined approval-free 6-stage CDE pipeline, Client Finder, unified prioritization, exports, and both web UIs are implemented and operational (163 of 169 automated tests passing, including 100% of all 48 CDE, integration, and client discovery tests). A small set of known issues (most notably in `webhook_batch_pipeline.py`, partial Supabase mirroring, and `/api/download` validation) are documented transparently in Sections 12–13 so developers know exactly what to maintain and improve next.
