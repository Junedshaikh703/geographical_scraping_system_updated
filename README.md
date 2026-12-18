# Dakini AI — Unified Geographical Lead Discovery, Deep Account Research & Personalized Email Outreach Platform

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.119.0-009688.svg)](https://fastapi.tiangolo.com)
[![React 19](https://img.shields.io/badge/React-19.1-61dafb.svg)](https://react.dev)
[![SQLite WAL](https://img.shields.io/badge/SQLite-22_Tables_WAL-003B57.svg)](https://sqlite.org/wal.html)
[![LangGraph](https://img.shields.io/badge/LangGraph-6_Stage_CDE-6366f1.svg)](https://langchain-ai.github.io/langgraph/)

Dakini AI is an integrated B2B revenue intelligence platform built on a **single FastAPI backend**, a **canonical 22-table SQLite WAL database** (`data/dakini_discovery.db`, with optional Supabase dual-sync), and **live `.env` runtime configuration**. It connects three end-to-end systems without duplicating leads or requiring external SaaS subscriptions:

1. **System 1 — Geographical Lead Scraper & 5-Layer Discovery (`/`):** Discovers local B2B companies across cities and commercial hubs, crawls websites safely, verifies physical presence, extracts verified contacts, and exports to CSV, 6-sheet Excel (`.xlsx`), and CRM webhooks.
2. **System 2 — Customer Discovery Engine (`/cde`):** Runs a 6-stage LangGraph research pipeline on target accounts, cites claims, detects source conflicts, computes explainable ICP + Unified Priority scores, and discovers client portfolios via **Client Finder**.
3. **System 3 — AI-Powered Personalized Email Outreach (`/?section=outreach`):** Filters eligible leads through 8 validation/suppression gates, drafts evidence-grounded personalized emails via Gemini (with deterministic template fallback), enforces human review/approval by default, and dispatches queued messages through a crash-safe persistent SMTP worker.

---

## 1. End-to-End Architecture

```mermaid
flowchart LR
    ENV[".env Config UI (/?section=env)<br/>Gemini (AQ./AIza) + SMTP + Hot Reload"] -.->|"Updates live"| S1
    ENV -.->|"Updates live"| S2
    ENV -.->|"Updates live"| S3

    S1["1 · Scraper Dashboard (/)<br/>5-Layer Search -> Crawl -> PIN/STD & AI<br/>-> Score 0-100 & CRM Export"] -->|"Auto-CDE Top N (<=100)<br/>+ auto-redirect /cde"| S2["2 · CDE Workbench (/cde)<br/>6-Stage LangGraph Research + Conflict Cap<br/>+ Unified Priority + Client Finder"]
    S1 -->|"Manual or Auto-Rule"| S3["3 · AI Email Outreach (/?section=outreach)<br/>8 Eligibility Gates -> Grounded Drafts<br/>-> Preview/Approve -> Durable SMTP Queue"]
    S2 -.->|"Reads finished briefs"| S3

    S1 <--> DB[("Shared SQLite DB<br/>22 Tables (WAL)")]
    S2 <--> DB
    S3 <--> DB
```

### Dedicated Architecture & Workflow Docs
- **Simplified Architecture Reference:** [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md)
- **End-to-End Workflow Diagram:** [docs/END_TO_END_WORKFLOW_DIAGRAM.md](docs/END_TO_END_WORKFLOW_DIAGRAM.md) · [docs/workflow_diagram.svg](docs/workflow_diagram.svg)
- **Complete Technical Documentation:** [docs/UPGRADED_COMPLETE_SYSTEM_DOCUMENTATION.md](docs/UPGRADED_COMPLETE_SYSTEM_DOCUMENTATION.md)
- **Live Interactive Viewer (when server runs):** `GET /architecture` & `GET /architecture.svg`

---

## 2. Core Capabilities by System

### System 1 · Geographical Scraper & Discovery (`/`)
- **Zero-Fabrication Evidence Trail:** Every extracted company identity, phone number (`+91` mobile/landline/toll-free), email, and location verification is stored with exact source URLs and excerpts in `company_evidence`.
- **5-Layer Public Web Discovery:** Combines regional seeds, Bing India, Yahoo India, DuckDuckGo, listicle harvesting, OpenStreetMap Overpass, Overture Maps (DuckDB), Wikidata, Wayback/Common Crawl, and MCA datasets while stripping 70+ social/directory/job domains.
- **Parallel Safe Crawling:** Politeness-enforced crawling across homepage, `/contact`, and `/about` pages with `robots.txt` caching, private/loopback SSRF IP blocking, and CAPTCHA detection.
- **AI + Deterministic Extraction:** Uses Gemini Flash (accepts both `AQ.` Authorization Keys and `AIza` keys via `x-goog-api-key` headers) with instant fallback to regex and Schema.org JSON-LD extraction.
- **Auto-CDE Handoff & Redirect:** Configurable **Top-N selector (`3`, `5`, `10`, `20`, `50`; API cap `100`)** with live ticker updates and optional automatic redirect to `/cde?run_id=...` upon completion (`N > 3` executes asynchronously while `/cde` polls stages live).
- **Exports & CRM Hub:** Instant CSV/6-sheet `.xlsx` exports plus HubSpot, Zoho CRM, Generic REST, and Universal Webhook sync with audit logs.

### System 2 · 6-Stage LangGraph CDE & Client Finder (`/cde`)
- **6-Stage Research Pipeline (`app/cde/`):** Sequential LangGraph execution covering `Discovery` → `Research` → `Decision Makers` → `Qualification (0–100)` → `Verification` → `Reporting`.
- **Evidence Citations & Conflict Guardrails:** Every Executive Summary claim links directly to retrieved source snippets, and unresolved contradictions automatically cap **Unified Priority** (`0.35 × Scraper + 0.65 × CDE`) at `69.9 (CONFLICT_CHECK)`.
- **Portfolio Client Finder:** Crawls `/clients`, `/case-studies`, and `/portfolio` pages (up to 15 pages), strips vendor/platform noise, enriches discovered clients, and chains new CDE runs.
- **Strict Isolation:** `app/cde/` contains zero outbound communication or email-sending logic; React 19 UI provides one-click **Email Outreach** and **Sync to CRM** bridges.

### System 3 · AI Personalized Email Outreach (`/?section=outreach`)
- **4-Step Guided Workspace:**
  1. **`1. Setup`:** Live SMTP status strip, one-click `.env` SMTP modal, Sender Business Profile form (with one-click **`✨ Fill Sample`** helper), and collapsible Post-Scrape Automation Rules.
  2. **`2. Campaigns & Leads`:** Horizontal lead eligibility filter + expandable advanced gates (`CDE Tier`, `Priority Band`, `Email Evidence`, `Completed CDE`), campaign builder, and campaign history.
  3. **`3. Preview & Approve`:** Side-by-side draft editor showing subject/body, decision-maker salutation guardrails, personalization explanation, and collapsible supporting source URLs.
  4. **`4. Queue & Analytics`:** Live delivery funnel metrics (distinguishing SMTP relay `accepted_by_smtp` semantics from unverified inbox reads), CSV export, audit logs, permanent opt-outs, and review-gated follow-ups.
- **8-Gate Eligibility & Suppression:** Blocks missing/malformed addresses, `noreply@` mailboxes, missing email provenance, failed qualification, duplicate outreach within `EMAIL_COOLDOWN_DAYS`, and permanently opted-out recipients.
- **Crash-Safe Durable Delivery (`EmailOutreachWorker`):** Uses persistent SQLite queue locking (`dispatch_phase = 'transmitting_smtp'`) to recover cleanly on restart without double-sending after mid-`DATA` drops, alongside exponential backoff retries and daily rate limits.

### Live `.env` Configuration Modal (`/?section=env`)
- Edit **Gemini keys (`AQ.` / `AIza`)**, **default models (`gemini-3.8-flash`, `gemini-3.5-flash-lite`)**, **CDE/Email LLM providers**, **SMTP presets (Gmail App Password / Outlook)**, and **webhook/Supabase knobs** straight from the UI.
- Secrets are saved atomically to `.env`, hot-reloaded in place across Scraper, CDE, and Email engines **without restarting the server**, and masked (`••••••••XXXX`) in all API responses.

---

## 3. Technology Stack

- **Backend & Orchestration:** Python 3.12+, FastAPI `0.119.0`, Uvicorn `0.38.0`, LangGraph `>=0.2.0`, Pydantic Settings
- **AI & LLM Providers:** Google Gemini REST API (`x-goog-api-key` supporting `AQ.` & `AIza`), optional Anthropic / OpenAI adapters, deterministic offline fallbacks
- **Crawling & Data:** `httpx`, `requests`, `beautifulsoup4`, `duckdb`, `pandas`
- **Databases:** SQLite 3 (WAL mode + `threading.RLock()`, 22 tables) via `sqlite3` + SQLAlchemy `>=2.0`, optional Supabase PostgreSQL dual-sync
- **Frontend UI:**
  - Dashboard, Outreach & `.env` Modal (`/`): Vanilla HTML5, CSS3, ES6 JavaScript (`app/static/`, zero build step)
  - CDE Workbench (`/cde`): React 19, TypeScript, Vite 6, Tailwind CSS v4, Lucide Icons (`frontend/src/` → `frontend/dist/`)
- **Testing:** `pytest` & `unittest` + local loopback RFC 5321 SMTP test server & `httpx.MockTransport`

---

## 4. Quick Start Guide

### Prerequisites
- Python **3.10+** (tested on **3.12.13** in `.venv`)
- Node.js **18+** *(only needed if modifying `frontend/src/`; pre-built `frontend/dist/` is already included)*

### Step 1: Create Virtual Environment & Install Dependencies
**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Step 2: Configure `.env` (Either via File or UI)
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
Or simply launch the server and click **`⚙️ .env Config`** in the top header (or open `http://127.0.0.1:8000/?section=env`) to paste your `GEMINI_API_KEY`, select `CDE_LLM_PROVIDER=gemini`, test the key, and configure optional Gmail/SMTP credentials directly from the browser.

*(Built-in React assets already live in `frontend/dist/`. If you edit `frontend/src/`, rebuild with `cd frontend; npm install; npm run build`.)*

### Step 3: Start the Application
```powershell
.\.venv\Scripts\python.exe run.py
```
Optional flags:
- `--port 8001` — run on a custom port
- `--kill` — terminate any existing process listening on the target port before starting
- `--no-reload` — disable Uvicorn file-watcher auto-reload

Open your browser to:
- **Scraper Dashboard:** `http://127.0.0.1:8000/`
- **CDE Workbench:** `http://127.0.0.1:8000/cde`
- **Email Outreach Workspace:** `http://127.0.0.1:8000/?section=outreach`
- **Live `.env` Settings Modal:** `http://127.0.0.1:8000/?section=env`
- **Interactive Architecture Viewer:** `http://127.0.0.1:8000/architecture`

### Non-Destructive Clean Demo Mode
To start with all dashboard counters at `0` without touching your existing `data/dakini_discovery.db`:
```powershell
$env:DATABASE_PATH = "data/demo_clean.db"
.\.venv\Scripts\python.exe run.py
```

---

## 5. Key Environment Variables

See [`.env.example`](.env.example) for the complete list across Sections 1–12:

| Variable | Purpose | Default / Example |
|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio key (`AQ.` Auth Key or `AIza` key) powering Scraper AI, CDE, & Email drafting | *(Optional — deterministic fallback when unset)* |
| `GEMINI_MODEL` | Default Gemini model (`CDE_GEMINI_MODEL` mirrors if unset) | `gemini-3.8-flash` |
| `CDE_LLM_PROVIDER` | LLM backend for CDE synthesis (`none \| gemini \| anthropic \| openai`) | `none` (`gemini` when key set) |
| `CDE_RESEARCH_PROVIDER` | Evidence source (`auto \| dakini_crawler \| tavily \| local_corpus`) | `auto` |
| `EMAIL_LLM_PROVIDER` | Outreach generation mode (`auto \| none \| gemini \| anthropic \| openai`) | `auto` |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_SECURITY` | Outbound mail relay (`smtp.gmail.com`, `587`, `starttls`) | Draft/Preview mode if blank |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | Relay login (for Gmail, use a 16-char Google App Password) | Env-only secret |
| `EMAIL_OUTREACH_API_KEY` | Protects send, campaign, and `.env` settings endpoints via `X-Outreach-API-Key` or Bearer header | Recommended for shared hosts |
| `EMAIL_OUTREACH_ALLOW_LOCAL_UNAUTH` | Allows localhost loopback sends without `EMAIL_OUTREACH_API_KEY` | `false` |
| `TAVILY_API_KEY` | Optional extra press search supplement for CDE | Optional |
| `DATABASE_PATH` | SQLite database location | `data/dakini_discovery.db` |

---

## 6. Autonomous Background Worker (CLI)

Process queued scraping runs or execute targeted city runs directly from CLI (`app/worker.py`):

```powershell
# Continuous polling daemon
.\.venv\Scripts\python.exe -m app.worker

# Process queued runs once and exit
.\.venv\Scripts\python.exe -m app.worker --once

# Execute a direct single-city autonomous scrape from CLI
.\.venv\Scripts\python.exe -m app.worker --run --city Mumbai --category "Digital Marketing" --limit 25
```

---

## 7. API Surface Overview (`102` API Endpoints + `7` App Routes)

- **Core Scraper, Campaigns, Exports & CRM (`38` routes):**
  - `/api/scrape`, `/api/runs/*`, `/api/campaign/start`, `/api/campaign/status`, `/api/campaign/stop`, `/api/worker/*`, `/api/data/{counts,phone-leads,qualified,discovery}`, `/api/export/{excel,companies,phone-leads,discovery}`, `/api/crm/*`, `/api/webhook/stream-batch`, `/api/database/status`
- **Runtime Environment Settings (`4` routes):**
  - `GET /api/settings/env`, `PUT /api/settings/env`, `POST /api/settings/reload`, `POST /api/settings/test-gemini`
- **Customer Discovery Engine (`/api/cde/*`, `22` routes):**
  - `/health`, `/icp`, `/icps`, `/companies`, `/runs`, `/runs/{id}/{detail,evidence,trace,report,metrics,sync-crm}`, `/batch`, `/clients/*`
- **Email Outreach (`/api/email/*`, `38` routes):**
  - `/config`, `/test-connection`, `/sender-profiles/*`, `/leads/eligible`, `/campaigns`, `/campaigns/{id}/{generate,messages,approve,send,pause,resume,cancel,analytics,export}`, `/messages/{id}/*`, `/worker/process`, `/suppressions/*`, `/followups/*`, `/automations/*`, `/logs`, `/unsubscribe/{token}`

*(Interactive OpenAPI Swagger UI is available at `http://127.0.0.1:8000/docs`.)*

---

## 8. Running Automated Tests

All AI/SMTP tests run safely offline using `httpx.MockTransport`, patched HTTP requests, and an in-process loopback SMTP test server (never sending real emails):

**Run Core Outreach, `.env` Config, Post-Scrape CDE & Extraction Suites:**
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_env_config.py tests/test_post_scrape_cde_flow.py tests/test_email_outreach.py tests/test_ai_extraction.py tests/test_client_discovery.py tests/test_cde_integration.py tests/test_api.py tests/cde/ -v
```

*(Note: Full unmocked scraper tests inside `tests/test_autonomous_worker.py` / `tests/test_backend.py` require internet/DNS access for live domain resolution.)*

---

## 9. Compliance, Security & Safeguards

- **Credential Protection:** Secrets live solely in `.env` / environment variables; API responses mask keys (`••••••••XXXX`), Gemini keys are passed via `x-goog-api-key` headers rather than URL query strings, and `.env` updates reject unallowlisted keys and control characters.
- **Endpoint Authorization:** Protected `/api/email/*` and `/api/settings/*` endpoints enforce `X-Outreach-API-Key` / Bearer checks (`hmac.compare_digest`) or restrict to loopback hosts (`127.0.0.1` / `localhost`). `tenant_id` partitions tenant records and is never treated as authentication.
- **SSRF & Polite Crawling:** Blocks DNS resolution to loopback, RFC 1918 private subnets, and cloud metadata IPs (`crawl_policy.py`), respects `robots.txt`, and halts cleanly on CAPTCHA challenges.
- **Responsible Outreach:** Enforces business email provenance, refuses to guess personal email addresses, defaults to preview/manual approval, processes permanent opt-outs via unguessable `/api/email/unsubscribe/{token}` links, and reports honest SMTP relay acceptance (`accepted_by_smtp`) without deceptive tracking pixels.

---

## 10. Project Directory Structure

```text
geographical_scraping_system-UI-DB-updates/
├── app/
│   ├── main.py                      # FastAPI entrypoint, lifespan SMTP worker, /api/settings/* & routers
│   ├── config.py                    # Central defaults, SQLite/Supabase settings & industry matrix
│   ├── models.py                    # Pydantic request/response schemas (Scrape, Campaign, CRM)
│   ├── worker.py                    # CLI autonomous background worker (--once, --run)
│   ├── services/                    # System 1: Discovery, Crawling, Extraction, Validation, Scoring,
│   │                                # Persistence (SQLite WAL), CRM Hub & Live .env Config (env_config.py)
│   ├── cde/                         # System 2: 6-stage LangGraph CDE, LLM providers, Client Finder, ICPs
│   ├── email_outreach/              # System 3: 19-file AI Email Outreach package, queue & SMTP worker
│   └── static/                      # Vanilla JS UI (Dashboard, Simplified Outreach Workspace, .env Modal)
├── frontend/                        # React 19 + TypeScript + Tailwind v4 SPA for /cde (dist/ prebuilt)
├── data/                            # Runtime SQLite DB (dakini_discovery.db), exports, CDE runs & evidence/
├── docs/                            # SYSTEM_ARCHITECTURE.md, END_TO_END_WORKFLOW_DIAGRAM.md, SVG & docs
├── scripts/                         # Utility maintenance, Supabase migration & diagram scripts
├── searxng/                         # Docker Compose & config for optional local SearXNG gateway
├── tests/                           # pytest/unittest suites (API, Extraction, CDE, Env Config, Email Outreach)
├── .env.example                     # Environment configuration template
├── architecture_diagram.svg         # Root SVG architecture diagram served at /architecture.svg
├── export_db_to_excel.py            # 6-sheet Excel workbook exporter
├── requirements.txt                 # Python dependencies
├── run.py                           # Master Uvicorn application launcher
└── supabase_schema.sql              # PostgreSQL / Supabase DDL schema
```
