# Unified System Integration Report: Dakini Geographical Lead Scraper + Customer Discovery Engine

## 1. Overall System Introduction

### What Is the Unified System?
The Unified Dakini AI System combines the **Dakini Geographical Lead Scraper** with the **Customer Discovery Engine (CDE)** inside one FastAPI application, one SQLite/PostgreSQL persistence layer, and two connected browser surfaces:
- **Lead Discovery Dashboard** at `/` (served from `app/static/`)
- **Customer Discovery & BDA Governance Workbench** at `/cde` (built from `frontend/` using React, Vite, and TypeScript)

### Why Was the Integration Needed?
Previously, the two systems operated separately:
- **Dakini Scraper** excelled at finding B2B businesses by city, commercial locality, and industry; verifying physical offices through PIN codes and landline STD codes; deduplicating records; extracting phone/email/website details; and pushing leads to exports and CRMs. However, it stopped at shallow contact and category extraction.
- **Customer Discovery Engine (CDE)** excelled at structured multi-stage company research, decision-maker verification, evidence tracking, rubric-based ICP scoring, independent review gates, retry/rework loops, and Business Development Associate (BDA) approval boundaries—but relied primarily on static JSON files (`data/evidence/sarvam`) and lacked geographical business discovery.

### What Problem Does It Solve?
Sales and BDA teams previously received spreadsheets of scraped businesses without understanding *what each company actually offers, which leadership roles exist on public pages, how closely the company fits a campaign's target customer criteria, whether facts conflict across sources, or what hypothesis justifies outreach*. Merging the two systems turns geographical company lists into **reviewed, evidence-cited prospect dossiers with unified prioritization and human approval controls**.

### Who Will Use It?
- **Business Development Associates (BDAs) and Sales Researchers** who run city/industry campaigns, inspect prospect evidence, resolve source conflicts, and approve/reject accounts before CRM handoff.
- **Campaign Managers / Operators** who configure campaign-specific Ideal Customer Profile (ICP) criteria and monitor discovery, qualification, and export readiness.
- **Engineering and Data Teams** who maintain crawlers, review rules, database migrations, and CRM/webhook integrations.

---

## 2. What the Unified System Does

From start to finish, the unified application performs ten connected operations:
1. **Campaign & ICP Configuration**: Accepts target geography (`country`, `state`, `city`, optional `locality`), industry vertical (`category`), lead target (`limit` / `target_limit`), optional campaign-specific ICP rules (`target_offerings`, `required_signals`, `exclusion_signals`, `criteria_weights`), and optional `tenant_id`.
2. **Geographical Business Discovery**: Expands location- and vertical-aware queries via `generate_discovery_queries`, runs public-web discovery across Bing HTML, Yahoo India, DuckDuckGo HTML/Lite, listicle harvesting, and curated regional registries (`PublicWebDiscoveryGateway`), and queues candidate URLs in `UrlFrontier`.
3. **Policy-Safe Website Crawling & Validation**: Enforces SSRF private-IP blocking, `robots.txt` rules, anti-bot/CAPTCHA halting, and per-domain politeness (`crawl_policy.py`, `robots.py`), then crawls depth-1 homepage/about/contact/services pages (`crawler.py`).
4. **Extraction, Location Verification & Deduplication**: Classifies industry relevance (`classify_industry`), verifies physical headquarters/branch offices vs. casual service mentions (`verify_location`), extracts contact details (`extract_business_data`), validates India phone/email/URL syntax (`validate_lead`), computes Scraper Readiness (`score_lead`), and merges duplicates via `IndexedDeduplicator`.
5. **Non-Destructive Canonical Storage**: Upserts canonical companies into `companies` (`save_companies_batch`), stores deduplicated field proofs in `company_evidence`, and links multi-campaign discoveries in `campaign_companies` without wiping existing records or approved CDE results on server restart or re-scrape.
6. **Deep Research Evidence Retrieval**: Runs `DakiniCrawlerProvider` (or `LocalCorpusProvider` / `TavilyProvider` / `AutoResearchProvider`) to combine freshly crawled website pages with previously verified Dakini DB evidence (`companies` + `company_evidence`) into an `EvidenceStore`.
7. **Reviewed 6-Stage Customer Discovery Pipeline**: Executes sequential LangGraph stages (`discovery -> research -> decision_makers -> qualification -> verification -> reporting`), where every working agent's output is checked by a separate dedicated `ReviewAgent` against `EvidenceStore` before advancing.
8. **Campaign ICP Classification & Unified Prioritization**: Evaluates six weighted criteria (`industry_fit`, `business_fit`, `technical_fit`, `use_case_fit`, `commercial_relevance`, `buy_vs_build_headroom`) as `MET`, `PARTIAL`, `UNMET`, or `UNKNOWN`, and combines `lead_quality_score` + `cde_score` + review/conflict status into `unified_priority_score` and `priority_band`.
9. **Final Action Review & BDA Approval Gate**: `FinalActionReviewAgent` verifies end-to-end consistency before pausing at `AWAITING_BDA` (or halting at `NEEDS_HUMAN_REVIEW` / `FAILED`). No CRM sync (`NS-CRM`) or automated action executes until a human BDA explicitly approves the report and the step (`ActionGate`).
10. **Unified Exports & CRM Sync**: Exports CSV/Excel workbooks (`exporter.py`, `export_db_to_excel.py`) containing both scraper metrics and CDE priority/BDA columns, and dispatches BDA-approved profiles to configured CRMs/webhooks (`crm_service.py`).

---

## 3. Final System Architecture

```mermaid
flowchart TD
    UI["Dual UI Surfaces: Dashboard (/) + CDE Workbench (/cde)"] --> API["FastAPI Gateway (app/main.py + app/cde/api.py)"]

    API --> Camp["Campaign & ICP Config (campaign_icps, campaign_companies)"]
    API --> Disc["Geographical Discovery (query_generator, public_web_discovery, url_frontier)"]
    Disc --> Crawl["Policy-Gated Crawler (crawl_policy, robots, crawler)"]
    Crawl --> Prep["Classifier, Location Verifier, Extraction, Validation, IndexedDeduplicator"]
    Prep --> DB[("Unified SQLite / Supabase DB: companies, company_evidence, cde_runs, cde_events")]

    API --> CDEQueue["CDE Trigger & Async Executor (Engine + Duplicate Research Guard)"]
    CDEQueue --> Prov["Research Providers (DakiniCrawlerProvider, LocalCorpus, Tavily, Auto)"]
    DB --> Prov

    Prov --> Graph["LangGraph Supervisor (app/cde/supervisor.py)"]
    Graph --> WAgents["6 Working Agents + Dedicated Reviewers (Discovery -> Research -> DM -> Qual -> Verif -> Report)"]
    WAgents --> FinalRev["FinalActionReviewAgent"]
    FinalRev -->|Passed| BDA["Human BDA Gate (AWAITING_BDA -> APPROVE / REJECT / REWORK)"]
    FinalRev -->|Blocked / Retries Exhausted| HALT["NEEDS_HUMAN_REVIEW / FAILED"]
    BDA -->|NS-CRM Approved| CRM["ActionGate -> Dakini CRM Dispatch (crm_service.py)"]
    WAgents --> Priority["Unified Prioritization (prioritization.py) -> DB & Exports"]
```

### Major Components and Responsibilities
- **Unified Web & API Layer (`app/main.py`, `app/cde/api.py`, `app/models.py`)**: Serves the legacy Dakini API (`/api/scrape`, `/api/campaign/*`, `/api/data/*`, `/api/export/*`, `/api/crm/*`), mounts the CDE router at `/api/cde/*`, serves the built React workbench at `/cde`, and automatically triggers CDE on top scraped leads when `run_cde_top_n > 0`.
- **Geographical Scraping Core (`app/services/*`, `app/worker.py`)**: Owns search query expansion, public-web candidate discovery, SSRF/robots safety, depth-1 crawling, Indian location/PIN verification, contact regex/Gemini extraction, and `IndexedDeduplicator`.
- **Customer Discovery Engine (`app/cde/*`)**: Owns deep profile extraction, business opportunity/pain-point inference, leadership verification, campaign ICP scoring, cross-source contradiction detection, Markdown prospect reporting, LangGraph supervisor retries, and BDA gating.
- **Unified Persistence (`app/services/persistence.py`, `app/cde/store.py`, `supabase_schema.sql`)**: Shares `data/dakini_discovery.db` via SQLite WAL + SQLAlchemy ORM (with optional Supabase mirroring), linking `companies.cde_run_id` and `cde_runs.company_id`.

---

## 4. Complete End-to-End Workflow

### Step-by-Step Lifecycle
1. Operator submits a scrape (`POST /api/scrape`) or multi-locality campaign (`POST /api/campaign/start`) with optional custom ICP fields (`icp_profile` / `icpRequiredSignals`).
2. Scraper discovers public-web candidates across city/locality queries, crawls permitted sites, verifies industry match and physical address presence, validates Indian phones/emails, scores contact/geo readiness (`lead_quality_score`), deduplicates records, and upserts canonical rows into `companies` + `campaign_companies`.
3. CDE launches either automatically for top leads (`run_cde_top_n > 0`), in batch (`POST /api/cde/batch`), or per row from `/` or `/cde` (`POST /api/cde/runs`, sync or `async_mode=true`).
4. Duplicate research guard checks `find_latest_run` by `(company_id / website, icp_hash, tenant_id)`; matching non-failed runs are reused unless `force_refresh=true`.
5. `DakiniCrawlerProvider` loads fresh crawled pages plus cached `companies` / `company_evidence` into `EvidenceStore`.
6. LangGraph `Engine` steps through all 6 stages sequentially. If a stage `ReviewAgent` rejects output (`REJECTED` / `NEEDS_REVISION`), the supervisor returns structured `Issue` feedback for up to `default_max_retries` (default `2`) rework attempts before either approving or halting at `NEEDS_HUMAN_REVIEW`.
7. `FinalActionReviewAgent` audits score arithmetic, conflict disclosure, unverified emails, and BDA approval flags on every next step. If clean, run status enters `AWAITING_BDA` and `update_company_cde_status` updates `unified_priority_score` and `priority_band`.
8. In `/cde`, a BDA inspects evidence quotes, reviews unresolved conflicts, and submits `APPROVE`, `REJECT`, or `REQUEST_MODIFICATIONS`. Once `APPROVED_BY_BDA` with `next_step_decisions={"NS-CRM": true}`, `ActionGate` allows CRM synchronization.

### Practical Example (`Acme Digital`, Mumbai)
1. **Geographical Discovery**: Scraping Mumbai for `"Digital Marketing"` discovers `https://www.acmedigital.in`, verifies a physical Mumbai presence (`+919820112233`, `hello@acmedigital.in`), and assigns `lead_quality_score = 82` (`UNRESEARCHED` preview `32.8`).
2. **Deep Research & DM Extraction**: Clicking **Deep Discovery** (or `run_cde_top_n=1`) runs CDE against Mumbai homepage and `/contact` pages. `DiscoveryAgent` captures service offerings (`Performance Marketing`, `PPC`, `SEO`); `ResearchAgent` maps campaign rules (`C1`, `C2`, `G1`–`G5`) as hedged inferences (`OPP-*`); `DecisionMakerAgent` extracts `Aarav Mehta (CEO)` and `Priya Nair (Co-Founder)` verbatim without inventing personal emails/phones.
3. **Qualification & Prioritization**: Against a campaign ICP requiring `Performance Marketing` and `Marketing Automation` in Mumbai, `QualificationAgent` scores `industry_fit`, `business_fit`, `technical_fit`, `use_case_fit` (capped at `3.0/5` because no explicit RFP/vendor procurement quote exists), `commercial_relevance`, and `buy_vs_build_headroom`, grading each criterion `MET` / `PARTIAL` / `UNMET` / `UNKNOWN`. Combining `lead_quality_score` (35%) and `cde_score` (65%) yields a `P1_IMMEDIATE` or `P2_PROMISING` band—distinct from unproven buying intent.
4. **BDA Gate**: BDA reviews the 13-section Markdown report at `/cde`, approves `NS-CRM`, and clicks dispatch to sync the enriched prospect to CRM.

---

## 5. How Both Systems Work Together

| Responsibility | Geographical Lead Scraper (`app/services`) | Customer Discovery Engine (`app/cde`) |
|---|---|---|
| **Geographical Search & Locality Sharding** | Primary owner (`query_generator.py`, `public_web_discovery.py`) | Does not replace geo discovery; focuses on target-company evidence |
| **Safe Web Crawling** | Primary owner (`crawl_policy.py`, `robots.py`, `crawler.py`) | Reuses `crawl_website` via `DakiniCrawlerProvider` |
| **Address / PIN & Phone Validation** | Primary owner (`location_verifier.py`, `validation.py`) | Consumes verified DB facts as corroborating `DB1` record |
| **Deduplication** | Entity merge via `IndexedDeduplicator` (CIN, domain, phone, name) | Job dedupe via `find_latest_run` (`company_id` + `icp_hash`) |
| **Deep Research & Opportunity Hypotheses** | Basic homepage/about profile extraction | Primary owner (`DiscoveryAgent`, `ResearchAgent`, `VerificationAgent`) |
| **Decision-Maker Verification** | Single primary `contact_person` / `contact_role` extraction | Multi-person employment extraction, relevance ranking, role-conflict audit |
| **ICP Scoring & Review Gates** | Contact/geo/authority readiness (`lead_quality_score`) | Campaign ICP rubric (`cde_score`), stage reviewers, rework loops, BDA `ActionGate` |
| **Persistence, Exports & CRM** | Owns master tables, CSV/XLSX exports, HubSpot/Zoho/Webhook push | Writes `cde_runs`/`cde_events`; `NS-CRM` dispatches via Dakini `crm_service.py` |

---

## 6. AI Agents and Automation

All code below was inspected directly in the repository. **Deterministic logic and real LLM execution are kept strictly distinct:**

### Multi-Agent Roles (`app/cde/agents/`)
1. `DiscoveryAgent` / `DiscoveryReviewAgent`: Verifies company identity from official-domain sources, extracts offerings verbatim, identifies gaps. **Deterministic** extraction + rule matching (plus optional LLM semantic check in reviewer).
2. `ResearchAgent` / `ResearchReviewAgent`: Builds topic-indexed `FACT` claim pools (`build_pool`), fires ICP `SignalRule` hypotheses (`run_rules`), flags source conflicts/staleness/exclusions. **Deterministic primary extraction**, plus an **optional evidence-gated Gemini enhancement** (`_llm_synthesize_opportunities`) that runs *only* when `CDE_LLM_PROVIDER` is configured (non-`none`), proposing hedged opportunities strictly referencing existing `FACT` IDs.
3. `DecisionMakerAgent` / `DecisionMakerReviewAgent`: Extracts executives from explicit employment patterns (`sarvam` vs `GENERAL_EMPLOY`), rejects non-person tokens, never fabricates contact details, and detects conflicting titles (`detect_role_conflicts`). **Deterministic**.
4. `QualificationAgent` / `QualificationReviewAgent`: Evaluates the 6 weighted criteria (`score_icp`) using resolved campaign ICP rules, classifies criteria as `MET` / `PARTIAL` / `UNMET` / `UNKNOWN`, caps `use_case_fit <= 3.0` without explicit vendor demand, and re-scores independently in the reviewer. **Deterministic**.
5. `VerificationAgent` / `VerificationReviewAgent`: Corroborates quotes across retrieved sources (`CONFIRMED`, `SINGLE_SOURCE_OFFICIAL`, `SINGLE_SOURCE_PRESS`, `CONFLICTING`, `POSSIBLY_OUTDATED`) and never auto-resolves contradictions. **Deterministic**.
6. `ReportingAgent` / `ReportingReviewAgent`: Generates the 13-section Markdown report (`REQUIRED_SECTIONS`) with inline `[C-*]` / `[OPP-*]` citations, disclosures, and `NextStep(requires_bda_approval=True)`. **Deterministic**.
7. `FinalActionReviewAgent`: Cross-checks every stage trace, score consistency, conflict disclosure, unverified emails, and BDA gating across the entire workflow. **Deterministic**.
8. `ReviewAgent.semantic_issues` (`base.py`): When `CDE_LLM_PROVIDER != "none"`, performs a second-pass LLM JSON audit listing any claims unsupported by quoted text. On `LLMUnavailable`, records a `minor` issue instead of silently approving.

### Scraper AI Component (`app/services/extraction.py`)
- `_extract_with_ai` calls Google Gemini (`generateContent` REST endpoint) when `GEMINI_API_KEY` is configured and network is available, validating responses against `ExtractedBusinessProfile` (Pydantic) and falling back cleanly to DOM/regex extraction when unavailable or HTTP 4xx/5xx occurs.

### LLM & Model Configuration Reality
- Default `CDE_LLM_PROVIDER` in `app/cde/config.py` and `app/main.py` is **`"none"`** (all CDE workflows run deterministically with 0 LLM tokens unless explicitly enabled).
- Default Gemini model in codebase and `.env.example` was updated from deprecated `gemini-2.0-flash` to **`gemini-3.8-flash`** (`gemini-2.0-flash` returned HTTP 404 when probed live during integration verification; note that local `.env` still specifies `GEMINI_MODEL=gemini-2.0-flash` until updated by the operator).

---

## 7. Database and Information Flow

All state shares **`data/dakini_discovery.db`** (SQLite WAL mode) with matching PostgreSQL DDL in `supabase_schema.sql`:

- **`companies`**: Canonical master business table (`company_id` PK). Holds scraped attributes, `lead_quality_score` / `score_reason`, CDE linkage (`cde_run_id`, `bda_status`, `cde_score`, `cde_tier`), unified prioritization (`unified_priority_score`, `priority_band`, `priority_reason`), and `tenant_id`.
- **`company_evidence`**: Field-level crawled proofs and excerpts linked via `company_id` FK (deduplicated before insert on re-scrapes).
- **`campaign_companies`**: Many-to-many junction table (`UNIQUE(campaign_id, company_id)`) allowing multiple campaigns (`research_runs.run_id` / `camp_*`) to reference one canonical company without duplication.
- **`campaign_icps`**: Stores campaign-specific ICP rules (`target_cities`, `target_offerings`, `required_signals`, `exclusion_signals`, `criteria_weights`, `tenant_id`).
- **`cde_runs` & `cde_events`**: Stores serialized `WorkflowState`, `company_id`, `campaign_id`, `icp_id`, `icp_hash`, `tenant_id`, token/cost telemetry (`llm_tokens_in`, `llm_tokens_out`, `estimated_cost_usd`), and every audit event (`RUN_QUEUED`, `WORK_FINISHED`, `REVIEW_DECISION`, `REWORK_REQUESTED`, `STAGE_HALTED`, `BDA_DECISION`, `ACTION_EXECUTED`).
- **`discovered_urls`, `crawl_frontier`, `domain_policy`, `research_runs`, `research_checkpoints`, `crm_destinations`, `crm_export_logs`**: Operational scraper and CRM audit tables.

### Scoring Separation & Unified Prioritization (`app/cde/prioritization.py`)
- **`lead_quality_score` (0–100)**: Contact reachability (35), geographical/PIN grounding (25), industry alignment (20), executive/MCA/proof authority (20).
- **`cde_score` (0–100)**: Weighted 6-criterion ICP fit based strictly on verified `FACT` quotes and bounded `use_case_fit` inferences.
- **`unified_priority_score` (0–100) & `priority_band`**:
  - `REJECTED` (`0.0`) when `REJECTED_BY_BDA`
  - `RESEARCH_FAILED` (`0.4 * scraper`) when `FAILED` (without corrupting existing approved company records)
  - `UNRESEARCHED` (`0.4 * scraper`) when CDE has not completed
  - `REVIEW_REQUIRED` (`min(0.35 * scraper + 0.65 * cde, 69.9)`) when `NEEDS_HUMAN_REVIEW` or unresolved source conflicts exist
  - `P1_IMMEDIATE` (`composite >= 70`, `cde >= 65`, `scraper >= 55`), `P2_PROMISING` (`>= 50`), or `P3_NURTURE` (`< 50`) when reviewed (`AWAITING_BDA` or `APPROVED_BY_BDA`)

---

## 8. Technology Stack

| Layer | Technology / Library | Purpose in Unified System |
|---|---|---|
| Backend API | Python 3.14, FastAPI `0.119.0`, Uvicorn `0.38.0` | Unified REST API, SPA static serving, campaign/scrape triggers |
| Multi-Agent Orchestration | LangGraph `1.3.3`, LangChain Core `1.9.5` | Supervisor state machine, retry/rework routing, BDA pause boundaries |
| Data Validation & Config | Pydantic `2.12.5`, pydantic-settings `2.16.4` | Typed stage contracts, ICP schemas, `.env` settings binding |
| Database & ORM | SQLite (WAL), SQLAlchemy `2.1.10`, Supabase PostgREST (`supabase_schema.sql`) | Canonical lead storage, campaign linkage, `cde_runs` / `cde_events` |
| Web Crawling & Parsing | `requests` `2.32.5`, `httpx` `0.29.0`, `beautifulsoup4` `4.14.2` | Search discovery, robots/SSRF-safe crawling, HTML/JSON-LD extraction |
| LLM Integrations | Google Gemini REST (`GeminiProvider`, default `gemini-3.8-flash`), Anthropic/OpenAI adapters | Optional AI extraction and evidence-gated research/semantic review |
| Frontend UIs | Vanilla JS (`app/static/`), React `19.1.0`, TypeScript `~5.8.3`, Vite `6.3.5`, TailwindCSS `4.1.4`, `lucide-react`, `react-markdown` | Operational dashboard (`/`) + BDA Governance Workbench (`/cde`) |
| Testing | `pytest` `9.2.0`, Python `unittest` | Unit, review-gate, rework, HITL, and end-to-end integration tests |

---

## 9. Existing and Newly Added Features

- **Preserved Existing Functionality**: Multi-engine public-web discovery, city/locality sharded campaigns, SSRF & `robots.txt` policy controls, `IndexedDeduplicator`, `verify_location`, `score_lead`, CRM integrations (HubSpot, Zoho, Webhook), CSV/XLSX exports, no-outreach safety guardrails, and Sarvam `local_corpus` regression support.
- **Integrated & Consolidated**: `DakiniCrawlerProvider` (`app/cde/research_providers.py`) feeding live crawl + SQLite `company_evidence` into CDE; `ActionGate` (`NS-CRM`) wired to `crm_service.py`; unified `/` and `/cde` UI navigation; single SQLite database.
- **Newly Added / Improved in Phase 2**:
  - Removed destructive `DELETE FROM companies` wipes in `run.py` startup (`init_db` + `reset_city_scrape_state(..., clear_companies=False)`) and `orchestrator.py`.
  - Added `campaign_icps` & `campaign_companies` tables plus `tenant_id` filtering across APIs.
  - Parameterized CDE agents and `QualificationAgent` / `QualificationReviewAgent` per campaign ICP with explicit `MET` / `PARTIAL` / `UNMET` / `UNKNOWN` criterion status.
  - Added `app/cde/prioritization.py` unified scoring & conflict/human-review priority capping.
  - Added background async CDE execution (`ThreadPoolExecutor` + `async_mode`), duplicate research prevention (`find_latest_run` + `force_refresh`), per-run token/cost persistence, optional Gemini opportunity synthesis (`_llm_synthesize_opportunities`), updated CSV/XLSX exports (`exporter.py`, `export_db_to_excel.py`), and updated `/`/`/cde` UIs.

---

## 10. Current Implementation Status

| Capability / Component | Classification | Notes |
|---|---|---|
| Geographical scraper pipeline, dedupe, PIN/STD grounding, CRM/CSV/XLSX export | **Fully implemented and tested (offline/mocked)** | Live search engines depend on outbound network access outside sandbox |
| CDE 6-stage LangGraph workflow, reviewers, rework loops, `FinalActionReviewAgent`, `ActionGate` | **Fully implemented and tested** | 86 CDE unit/review/HITL/state tests passing |
| Non-destructive upsert, `campaign_icps`, `campaign_companies`, unified priority, async CDE queue, dedupe guard, tenant filtering | **Fully implemented and tested** | Verified by 10 integration tests in `tests/test_cde_integration.py` |
| Unified `/cde` SPA bundle & `/` dashboard bridge | **Fully implemented and tested** | Built with `tsc -b && vite build` and smoke-tested via `TestClient(app)` (`/`, `/cde`, JS/CSS assets HTTP 200) |
| Gemini LLM synthesis & review (`GeminiProvider`, `_extract_with_ai`) | **Implemented; tested with mock transport; live endpoint verified partially** | `MockTransport` integration tests pass; live probe confirmed `gemini-2.0-flash` returns HTTP 404 (deprecated) and `gemini-3.8-flash` reached Google API (returned transient HTTP 503 high demand) |
| Tavily web search (`TavilyProvider`), Supabase live sync, Overture/Wikidata/MCA/AllThePlaces enrichment | **Partially implemented / Environment-dependent** | `TAVILY_API_KEY` not set; `USE_SUPABASE=false`; `data/external/company_master_data.csv` and `data/external/alltheplaces` absent on disk |
| Automated outbound email / messaging | **Not implemented (Intentionally prohibited)** | Verified by `test_no_outreach_code_exists_in_package` |

### Known Limitations
- All CDE working agents default to `CDE_LLM_PROVIDER=none` (deterministic extraction and regex rule matching) until `CDE_LLM_PROVIDER=gemini` (or `anthropic` / `openai`) is enabled in `.env`.
- Local `.env` still sets `GEMINI_MODEL=gemini-2.0-flash` and must be updated to `gemini-3.8-flash` in the environment to avoid overriding the updated code default.
- Sandbox environment blocks outbound internet (`[Errno 11001] getaddrinfo failed`), so live web crawling in `tests/test_autonomous_worker.py` fails offline.
- Pre-existing uncommitted modifications in `app/services/webhook_batch_pipeline.py` (left unstaged by user request) currently cause failures in `tests/test_webhook_batch_pipeline.py`.

---

## 11. Testing Results

Executed after the final code edit using the project virtual environment (`.venv\Scripts\python.exe`):

1. **CDE Unit + Unified Integration Test Suite**:
   - Command: `pytest tests/cde tests/test_cde_integration.py -v`
   - Result: **96 passed, 0 failed, 1 warning in 19.73s** (86 CDE suite tests across agents, review gates, rework loops, HITL, metrics, and API + 10 end-to-end integration tests covering Gemini mock transport, `DakiniCrawlerProvider`, offline fallback, `ActionGate` CRM sync, post-scrape `run_cde_top_n`, non-destructive re-scrape & multi-campaign linkage, campaign ICP & unified prioritization, async execution & duplicate guard, LLM token telemetry, and CSV exports / tenant isolation).
2. **Dakini Core Offline Unit Test Suites**:
   - Command: `python -m unittest tests.test_api tests.test_backend tests.test_scoring tests.test_crm_service tests.test_phone_extraction tests.test_ai_extraction tests.test_autonomous_system tests.test_campaign_telemetry -v`
   - Result: **89 tests run in 2.705s — OK (all 89 passed)**.
3. **Full `unittest` Discovery Baseline (Pre-Phase-2B/2C Network Check)**:
   - Command: `python -m unittest discover -s tests -p "test_*.py" -v`
   - Result: **107 tests run — 103 passed, 3 failures, 1 error**:
     - `tests/test_autonomous_worker.py` (2 failures: `test_execute_multi_locality_campaign`, `test_run_sweep`) failed because outbound web requests are blocked in sandbox (`Crawled 0/9 websites`).
     - `tests/test_webhook_batch_pipeline.py` (1 failure: `test_02_batch_pipeline_n10_with_duplicates`; 1 error: `test_08_invalid_url_scheme_graceful_handling` `UnboundLocalError: error_msg`) caused by pre-existing uncommitted changes in `app/services/webhook_batch_pipeline.py` (preserved untouched per operator instruction).
4. **Frontend Type-Check, Production Build & FastAPI Route Smoke Test**:
   - `npm run build` (`tsc -b && vite build`): exited 0 (`dist/index.html`, `dist/assets/index-Br5-rlbB.css`, `dist/assets/index-DQB6U_-I.js`).
   - `TestClient(app)` check: `/` (`200`), `/cde` (`200`), rebuilt JS/CSS assets (`200`), `/api/health` (`{'status': 'ok'}`), `/api/cde/health` (`200`), `/api/cde/icp` (`200`), `/api/cde/icps` (`200`).
5. **Live Gemini API Probe (External Network)**:
   - `gemini-2.0-flash` returned HTTP `404` (`models/gemini-2.0-flash is no longer available`); `gemini-3.8-flash` reached `generativelanguage.googleapis.com` and returned transient HTTP `503` (`UNAVAILABLE`, high demand).

---

## 12. How to Run the Unified System

1. **Activate Python Virtual Environment & Install Dependencies**:
   ```powershell
   cd d:\geographical_scraping_system_updated\geographical_scraping_system-UI-DB-updates
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **(Optional) Rebuild React Workbench Frontend (`/cde`)**:
   ```powershell
   cd frontend
   npm install
   npm run build
   cd ..
   ```
3. **Configure Environment Variables (`.env`)**:
   - Set `GEMINI_API_KEY` and `GEMINI_MODEL=gemini-3.8-flash`
   - Optional: `CDE_LLM_PROVIDER=gemini` (or keep `none` for deterministic-only CDE) and `CDE_RESEARCH_PROVIDER=auto`
   - Optional: `TAVILY_API_KEY=...` for press search corroboration
4. **Start the Unified Server**:
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
   - Dakini Lead Discovery Dashboard: `http://127.0.0.1:8000/`
   - CDE & BDA Governance Workbench: `http://127.0.0.1:8000/cde`
   - API Docs (Swagger UI): `http://127.0.0.1:8000/docs`
5. **Run Verification Tests**:
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/cde tests/test_cde_integration.py -v
   .\.venv\Scripts\python.exe -m unittest tests.test_api tests.test_backend tests.test_scoring tests.test_crm_service tests.test_phone_extraction tests.test_ai_extraction tests.test_autonomous_system tests.test_campaign_telemetry -v
   ```

---

## 13. Future Improvements

1. **Resolve Pre-Existing `webhook_batch_pipeline.py` Regression & Update Local `.env`**: Fix the unbound `error_msg` bug in `app/services/webhook_batch_pipeline.py` and set `GEMINI_MODEL=gemini-3.8-flash` in local `.env`.
2. **Live Production End-to-End Gemini & Crawler Run**: Execute a live campaign outside sandbox with `CDE_LLM_PROVIDER=gemini` (and retry/backoff on transient HTTP `503`) to benchmark token cost, latency, and semantic review hit rate on real public websites.
3. **Persistent Multi-Worker Queue for CDE Jobs**: Move in-memory `ThreadPoolExecutor` jobs in `Engine` onto a durable SQLite/Postgres worker queue (`app/worker.py`) so interrupted async CDE jobs automatically resume after process restarts.
4. **Richer External Corroboration Sources**: Populate optional datasets (`company_master_data.csv` for MCA CIN verification, SearXNG local container via `searxng/docker-compose.yml`, and `TAVILY_API_KEY`) to raise `CONFIRMED` multi-source corroboration rates above single-source official websites.
5. **Authentication & Multi-Tenant RBAC**: Enforce JWT/API-key authentication on `/api/*` and `/api/cde/*` so `tenant_id` isolation and BDA `actor` identity cannot be spoofed across workspaces.

---

## 14. Conclusion

The Dakini Geographical Lead Scraper and Customer Discovery Engine now operate as one integrated lead-intelligence platform. Dakini preserves its city- and locality-driven web discovery, physical address grounding, contact validation, deduplication, and CRM/export ecosystem, while the Customer Discovery Engine adds campaign-specific ICP rules, deeper company and decision-maker research, independent reviewer verification, retry/rework controls, unified conflict-aware prioritization, and a BDA human approval gate—all stored safely in a single non-destructive database and accessible through one unified application.
