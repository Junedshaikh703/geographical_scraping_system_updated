import asyncio
from contextlib import asynccontextmanager
import hmac
import logging
import os
from pathlib import Path
import time
from typing import Any, Optional
import uuid
import warnings

# Suppress known Pydantic V1 compat UserWarning on Python 3.14+
warnings.filterwarnings(
    "ignore",
    category=UserWarning,
    module=r"fastapi\._compat\.v1",
)
warnings.filterwarnings(
    "ignore",
    message=r".*Core Pydantic V1 functionality isn't compatible.*",
)

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import DATA_DIR, INDUSTRY_CONFIG
from app.logging_config import (
    EXECUTION_LOG_FILE,
    configure_execution_logging,
    get_recent_execution_logs,
    log_execution,
    request_id_var,
)
from app.models import (
    CRMDestinationCreate,
    CRMDestinationUpdate,
    CRMExportRequest,
    CRMTestConnectionRequest,
    CampaignStartRequest,
    ScrapeRequest,
    ScrapeResponse,
    WebhookStreamBatchRequest,
    WebhookStreamBatchResponse,
)
from app.services.autonomous_worker import AUTONOMOUS_ENGINE
from app.services.webhook_batch_pipeline import process_items_through_batch_pipeline
from app.services.crm_service import (
    export_city_leads_to_all_destinations,
    export_leads_dynamic,
    export_leads_to_destination,
    test_crm_connection,
)
from app.services.env_config import (
    get_env_config_status,
    reload_runtime_environment,
    test_gemini_connection,
    update_env_config,
)
from app.services.orchestrator import execute_autonomous_run
from app.services.persistence import (
    create_research_run,
    delete_crm_destination,
    get_crm_destination,
    get_latest_checkpoint,
    get_research_run,
    list_crm_destinations,
    list_crm_export_logs,
    list_research_runs,
    save_crm_destination,
    update_crm_destination,
)
from app.services.pipeline import run_pipeline
from app.cde.api import _run_summary as _cde_run_summary, build_cde_router
from app.cde.config import Settings as CDESettings
from app.cde.llm import LLMUnavailable, NullProvider, get_llm as get_cde_llm
from app.cde.store import Store as CDEStore
from app.cde.supervisor import Engine as CDEEngine
from app.email_outreach.api import _client_is_loopback, _extract_token, build_email_router
from app.email_outreach.config import get_email_settings
from app.email_outreach.email_queue import recover_stale_in_flight_messages
from app.email_outreach.email_service import get_email_service


configure_execution_logging()
api_logger = logging.getLogger("dakini.api")


class ExecutionLoggingMiddleware:
    """Attach X-Request-ID and record structured HTTP execution traces."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_in = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        req_id = (headers_in.get("x-request-id") or "").strip()[:36] or uuid.uuid4().hex[:12]
        token = request_id_var.set(req_id)

        method = scope.get("method", "GET")
        path = scope.get("path", "")
        is_noisy_static = path.startswith("/static/") or path.startswith("/cde/assets/")
        t0 = time.perf_counter()
        status_holder = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["code"] = int(message.get("status", 200))
                resp_headers = list(message.get("headers", []))
                resp_headers.append((b"x-request-id", req_id.encode("latin1")))
                message["headers"] = resp_headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            log_execution(
                api_logger,
                "HTTP_REQUEST_ERROR",
                f"{method} {path} raised {type(exc).__name__}",
                level=logging.ERROR,
                method=method,
                path=path,
                duration_ms=duration_ms,
                error=str(exc)[:200],
            )
            raise
        else:
            if not is_noisy_static and path != "/api/logs/recent":
                duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                code = status_holder["code"]
                lvl = logging.ERROR if code >= 500 else (logging.WARNING if code >= 400 else logging.INFO)
                log_execution(
                    api_logger,
                    "HTTP_REQUEST",
                    f"{method} {path} -> HTTP {code}",
                    level=lvl,
                    method=method,
                    path=path,
                    status_code=code,
                    duration_ms=duration_ms,
                )
        finally:
            request_id_var.reset(token)


class GracefulCancellationMiddleware:
    """Intercept cancellations and keyboard interrupts so server shutdown/reload is clean."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        except (asyncio.CancelledError, KeyboardInterrupt):
            # Cleanly absorb cancellation without logging raw ASGI exceptions
            pass


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    svc = get_email_service()
    try:
        recover_stale_in_flight_messages(db_path=svc.db_path)
        svc.worker.start()
    except Exception:
        pass
    try:
        yield
    finally:
        try:
            svc.worker.stop(timeout=3.0)
        except Exception:
            pass


app = FastAPI(
    title="Dakini AI - Autonomous Public-Web Business Discovery System",
    version="2.0.0",
    description=(
        "Industry and Location-Driven Autonomous Public-Web Discovery, "
        "Crawling, Business Data Extraction and Validation System."
    ),
    lifespan=_app_lifespan,
)

app.add_middleware(ExecutionLoggingMiddleware)
app.add_middleware(GracefulCancellationMiddleware)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CDE_FRONTEND_DIST = BASE_DIR.parent / "frontend" / "dist"


def get_cde_engine() -> CDEEngine:
    """Return singleton Customer Discovery Engine instance bound to the unified database."""
    if not getattr(app.state, "cde_engine", None):
        settings = CDESettings(
            research_provider=os.getenv("CDE_RESEARCH_PROVIDER", "auto"),
            llm_provider=os.getenv("CDE_LLM_PROVIDER", "none"),
        )
        try:
            llm = get_cde_llm(settings)
        except LLMUnavailable:
            llm = NullProvider()
        app.state.cde_engine = CDEEngine(
            settings,
            CDEStore(settings.database_url, settings.runs_dir),
            llm=llm,
        )
    return app.state.cde_engine


def trigger_cde_for_top_leads(
    leads: list[dict],
    top_n: int,
    city: str = "",
    category: str = "",
    campaign_id: str = "",
    icp_id: str = "",
    icp_profile: dict | None = None,
    tenant_id: str = "default",
    async_mode: bool = False,
    progress_cb: Optional[Any] = None,
) -> list[dict]:
    """Run Customer Discovery Engine multi-agent pipeline on top-N scraped leads with websites."""
    if top_n <= 0 or not leads:
        return []
    engine = get_cde_engine()
    from app.services.persistence import find_company_by_website_or_name

    eligible_targets = [
        lead for lead in leads
        if (lead.get("website") or "").strip() and (lead.get("company_name") or "").strip()
    ][:top_n]
    total_targets = len(eligible_targets)
    triggered: list[dict] = []
    for idx, lead in enumerate(eligible_targets, start=1):
        website = (lead.get("website") or "").strip()
        cname = (lead.get("company_name") or "").strip()
        if progress_cb:
            try:
                progress_cb(idx, total_targets, cname)
            except Exception:
                pass
        cid = lead.get("company_id") or ""
        if not cid:
            rec = find_company_by_website_or_name(website=website, company_name=cname, db_path=engine.settings.dakini_db_path)
            if rec:
                cid = rec.get("company_id", "")
        try:
            wf = engine.start(
                company=cname,
                website=website,
                instruction=f"Automated post-scrape deep discovery for {cname} ({city or lead.get('city', '')}).",
                company_id=cid,
                city=city or lead.get("city", ""),
                industry=category or lead.get("sector", ""),
                campaign_id=campaign_id,
                icp_id=icp_id,
                icp_profile=icp_profile,
                tenant_id=tenant_id,
                async_mode=async_mode,
            )
            summary = _cde_run_summary(wf)
            triggered.append(summary)
            if not async_mode:
                lead.update({
                    "company_id": cid or lead.get("company_id", ""),
                    "cde_run_id": wf.run_id,
                    "bda_status": wf.status,
                    "cde_score": summary.get("reported_score"),
                    "cde_tier": summary.get("reported_tier") or "",
                    "unified_priority_score": wf.unified_priority_score,
                    "priority_band": wf.priority_band or "",
                })
        except Exception as exc:
            triggered.append({"company": cname, "website": website, "status": "FAILED", "error": str(exc)})
    return triggered


class NoCacheStaticFiles(StaticFiles):
    """Static file handler that enforces immediate cache revalidation in browsers."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response


app.mount(
    "/static",
    NoCacheStaticFiles(directory=STATIC_DIR),
    name="static",
)


@app.get("/")
def home():
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/health")
@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/logs/recent")
def get_recent_logs(
    limit: int = Query(default=100, ge=1, le=500),
    logger_prefix: str = Query(default="", description="Optional logger prefix filter, e.g. dakini.extraction or dakini.cde"),
    level: str = Query(default="", description="Optional level filter: INFO, WARNING, ERROR"),
    event: str = Query(default="", description="Optional event name substring filter, e.g. GEMINI or CDE_STAGE"),
):
    """Return recent structured execution logs (secrets automatically redacted)."""
    items = get_recent_execution_logs(limit=limit, logger_prefix=logger_prefix, level=level, event=event)
    return {
        "count": len(items),
        "log_file": str(EXECUTION_LOG_FILE),
        "logs": items,
    }


@app.get("/api/industries")
def get_industries():
    """Return all configured industry categories and their active/disabled status."""
    return [
        {
            "name": cfg["name"],
            "identifier": cfg["identifier"],
            "status": cfg["status"],
            "subcategories": cfg.get("subcategories", []),
        }
        for cfg in INDUSTRY_CONFIG.values()
    ]


@app.post("/api/scrape", response_model=ScrapeResponse)
def scrape(request: ScrapeRequest):
    """Primary web discovery endpoint maintaining backward-compatible response contract."""
    try:
        from app.services.persistence import reset_city_scrape_state, save_campaign_icp
        reset_city_scrape_state(request.city, clear_companies=False)
        eff_icp_id = (getattr(request, "icp_id", "") or "").strip()
        eff_icp_profile = getattr(request, "icp_profile", None)
        eff_tenant = (getattr(request, "tenant_id", "default") or "default").strip()
        if eff_icp_profile:
            saved_icp = save_campaign_icp({**eff_icp_profile, "tenant_id": eff_tenant})
            eff_icp_id = saved_icp.get("icp_id", eff_icp_id)
        use_multi = bool(request.multi_locality or (request.limit > 100 and not request.locality))
        result = run_pipeline(
            city=request.city,
            category=request.category,
            limit=request.limit,
            state=request.state,
            country=request.country,
            locality=request.locality,
            phone_required=request.phone_required or request.phone_only,
            multi_locality=use_multi,
            webhook_url=request.webhook_url,
            batch_size=request.batch_size,
            icp_id=eff_icp_id,
            tenant_id=eff_tenant,
            defer_email_automation=True,
        )
        if getattr(request, "run_cde_top_n", 0) > 0:
            result["cde_runs_triggered"] = trigger_cde_for_top_leads(
                result.get("leads", []),
                top_n=request.run_cde_top_n,
                city=request.city,
                category=request.category,
                campaign_id=result.get("run_id", ""),
                icp_id=eff_icp_id,
                icp_profile=eff_icp_profile,
                tenant_id=eff_tenant,
                async_mode=bool(getattr(request, "run_cde_async", False)),
            )
        eff_camp_id = result.get("campaign_id") or result.get("run_id", "")
        if eff_camp_id:
            try:
                from app.email_outreach.email_campaign import schedule_scrape_completion_hook
                schedule_scrape_completion_hook(
                    scrape_campaign_id=eff_camp_id,
                    city=request.city,
                    category=request.category,
                    tenant_id=eff_tenant,
                    was_cancelled=False,
                )
            except Exception:
                pass
        return result
    except (asyncio.CancelledError, KeyboardInterrupt):
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        ) from exc


@app.get("/api/runs")
def get_runs(limit: int = Query(default=20, ge=1, le=100)):
    """Retrieve history of autonomous research runs."""
    return list_research_runs(limit=limit)


@app.get("/api/runs/{run_id}")
def get_run_details(run_id: str):
    """Retrieve execution metrics and latest checkpoint for a research run."""
    run = get_research_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Research run '{run_id}' not found.")
    checkpoint = get_latest_checkpoint(run_id)
    return {
        "run": run,
        "latest_checkpoint": checkpoint,
    }


@app.post("/api/runs")
def queue_research_run(request: ScrapeRequest):
    """Queue an autonomous research run for independent background worker execution."""
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    run_record = create_research_run(
        run_id=run_id,
        industry=request.category,
        city=request.city,
        state=request.state,
        country=request.country,
        trigger_type="api_queue",
    )
    return {
        "status": "queued",
        "run_id": run_id,
        "details": run_record,
        "message": "Run queued successfully. The autonomous worker will process it independently of the UI.",
    }


@app.post("/api/runs/{run_id}/resume")
def resume_run(run_id: str):
    """Resume an interrupted or partially completed research run."""
    run = get_research_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Research run '{run_id}' not found.")
    if run.get("execution_status") == "completed":
        return {"status": "already_completed", "run_id": run_id}

    result = execute_autonomous_run(
        city=run["city"],
        category=run["industry"],
        state=run.get("state", ""),
        country=run.get("country", "India"),
        locality=run.get("locality", ""),
        run_id=run_id,
        trigger_type="api_resume",
    )
    return {
        "status": "resumed_and_completed",
        "run_id": run_id,
        "result": result,
    }


@app.get("/api/download")
def download_csv(path: str):
    file_path = Path(path)

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="CSV file not found")

    return FileResponse(
        file_path,
        media_type="text/csv",
        filename=file_path.name,
    )


@app.get("/architecture")
def view_architecture():
    """Interactive architecture diagram viewer with one-click SVG/PNG export."""
    html_path = BASE_DIR.parent / "docs" / "architecture_diagram.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="Architecture diagram HTML not found")
    return FileResponse(html_path, media_type="text/html")


@app.get("/architecture.svg")
@app.get("/api/architecture/diagram")
def download_architecture_diagram():
    """Download vector SVG architecture diagram."""
    svg_path = BASE_DIR.parent / "architecture_diagram.svg"
    if not svg_path.exists():
        raise HTTPException(status_code=404, detail="Architecture diagram SVG not found")
    return FileResponse(
        svg_path,
        media_type="image/svg+xml",
        filename="dakini_autonomous_architecture.svg",
    )


@app.get("/api/export/excel")
def download_excel_export():
    """Download the master database as a modern multi-sheet Excel spreadsheet (.xlsx)."""
    xlsx_path = DATA_DIR / "companies_leads.xlsx"
    if not xlsx_path.exists():
        # Trigger export if not present
        from export_db_to_excel import main as run_export
        run_export()
    if not xlsx_path.exists():
        raise HTTPException(status_code=404, detail="No export data found.")
    return FileResponse(
        xlsx_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="dakini_master_leads_and_discovery.xlsx",
    )


@app.get("/api/export/discovery")
@app.get("/api/export/discovery/csv")
def download_discovery_csv():
    """Download all discovered candidate data as a universal CSV file."""
    csv_path = DATA_DIR / "all_discovery_data.csv"
    if not csv_path.exists():
        from export_db_to_excel import main as run_export
        run_export()
    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="No discovery export data found.")
    return FileResponse(
        csv_path,
        media_type="text/csv",
        filename="dakini_all_discovery_data.csv",
    )


@app.get("/api/export/discovery/excel")
def download_discovery_excel():
    """Download the complete discovery dataset in multi-sheet Excel format."""
    xlsx_path = DATA_DIR / "all_discovery_data.xlsx"
    if not xlsx_path.exists():
        from export_db_to_excel import main as run_export
        run_export()
    if not xlsx_path.exists():
        raise HTTPException(status_code=404, detail="No discovery export data found.")
    return FileResponse(
        xlsx_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="dakini_all_discovery_data.xlsx",
    )


@app.get("/api/export/companies")
def download_companies_csv(city: str = ""):
    """Download companies as CSV file, optionally filtered by desired location."""
    clean_city = city.strip()
    if clean_city:
        from app.services.exporter import export_csv
        import sqlite3
        from app.config import DATABASE_PATH
        conn = sqlite3.connect(DATABASE_PATH)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT * FROM companies WHERE LOWER(city) = LOWER(?) ORDER BY (phone != '') DESC, updated_at DESC",
                (clean_city,),
            ).fetchall()
            leads = [dict(r) for r in rows]
            slug = clean_city.lower().replace(" ", "_")
            out_path = DATA_DIR / f"{slug}_companies_leads.csv"
            export_csv(leads, out_path.name)
            return FileResponse(
                out_path,
                media_type="text/csv",
                filename=f"{slug}_companies_leads.csv",
            )
        finally:
            conn.close()

    csv_path = DATA_DIR / "companies_leads.csv"
    if not csv_path.exists():
        from export_db_to_excel import main as run_export
        run_export()
    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="No export data found.")
    return FileResponse(
        csv_path,
        media_type="text/csv",
        filename="dakini_companies_leads.csv",
    )


@app.get("/api/database/status")
def get_database_status():
    """Retrieve operational database status, connection metrics, and active provider."""
    from app.config import DATABASE_PATH, USE_SUPABASE, SUPABASE_URL
    from app.services.supabase_client import SUPABASE_CLIENT
    
    supabase_test = SUPABASE_CLIENT.test_connection()
    import sqlite3
    sqlite_ok = False
    sqlite_companies = 0
    try:
        with sqlite3.connect(DATABASE_PATH) as conn:
            sqlite_companies = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            sqlite_ok = True
    except Exception:
        pass

    active_provider = "supabase" if (USE_SUPABASE and supabase_test.get("connected")) else "sqlite"

    return {
        "active_provider": active_provider,
        "supabase": {
            "enabled": USE_SUPABASE,
            "configured": SUPABASE_CLIENT.is_configured,
            "connected": supabase_test.get("connected", False),
            "project_url": SUPABASE_URL if SUPABASE_CLIENT.is_configured else None,
            "message": supabase_test.get("message", ""),
        },
        "sqlite": {
            "available": sqlite_ok,
            "database_path": DATABASE_PATH,
            "total_companies_preserved": sqlite_companies,
        },
    }


@app.get("/api/data/counts")
def get_database_counts(city: str = ""):
    """Return phone, qualified, and discovery record counts, optionally filtered by desired location."""
    import sqlite3
    from app.config import DATABASE_PATH
    conn = sqlite3.connect(DATABASE_PATH)
    try:
        clean_city = city.strip()
        if clean_city:
            phone_count = conn.execute(
                "SELECT COUNT(*) FROM companies WHERE phone IS NOT NULL AND phone != '' AND LOWER(city) = LOWER(?)",
                (clean_city,),
            ).fetchone()[0]
            qualified_count = conn.execute(
                "SELECT COUNT(*) FROM companies WHERE LOWER(city) = LOWER(?)",
                (clean_city,),
            ).fetchone()[0]
            discovery_count = conn.execute(
                """
                SELECT COUNT(DISTINCT d.url_id) 
                FROM discovered_urls d
                LEFT JOIN companies c ON d.normalized_url = c.website OR (c.website != '' AND instr(d.normalized_url, c.website) > 0)
                WHERE LOWER(c.city) = LOWER(?) OR LOWER(d.discovery_query) LIKE LOWER(?)
                """,
                (clean_city, f"%{clean_city}%"),
            ).fetchone()[0]
            if discovery_count < qualified_count:
                discovery_count = qualified_count
        else:
            phone_count = conn.execute("SELECT COUNT(*) FROM companies WHERE phone IS NOT NULL AND phone != ''").fetchone()[0]
            qualified_count = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            discovery_count = conn.execute("SELECT COUNT(*) FROM discovered_urls").fetchone()[0]

        return {
            "city": clean_city,
            "phone_leads": phone_count,
            "qualified_companies": qualified_count,
            "discovery_records": discovery_count,
        }
    finally:
        conn.close()


@app.get("/api/data/qualified")
@app.get("/api/data/qualified-companies")
def get_database_qualified(
    city: str = "",
    campaign_id: str = "",
    tenant_id: str = "",
    limit: int = Query(default=1000, ge=1, le=5000),
):
    """Retrieve qualified leads from SQLite, optionally filtered by city, campaign, or tenant."""
    int_limit = getattr(limit, "default", limit)
    try:
        int_limit = int(int_limit)
    except (ValueError, TypeError):
        int_limit = 1000

    import sqlite3
    from app.config import DATABASE_PATH
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        clean_city = city.strip() if isinstance(city, str) else ""
        clean_camp = campaign_id.strip() if isinstance(campaign_id, str) else ""
        clean_tenant = tenant_id.strip() if isinstance(tenant_id, str) else ""

        if clean_camp:
            query = (
                "SELECT c.* FROM companies c "
                "INNER JOIN campaign_companies cc ON c.company_id = cc.company_id "
                "WHERE cc.campaign_id = ?"
            )
            params: list[Any] = [clean_camp]
            alias = "c."
        else:
            query = "SELECT * FROM companies WHERE 1=1"
            params = []
            alias = ""

        if clean_city:
            query += f" AND LOWER({alias}city) = LOWER(?)"
            params.append(clean_city)
        if clean_tenant:
            query += f" AND COALESCE({alias}tenant_id, 'default') = ?"
            params.append(clean_tenant)

        query += (
            f" ORDER BY COALESCE({alias}unified_priority_score, 0) DESC, "
            f"{alias}lead_quality_score DESC, ({alias}phone != '') DESC, {alias}updated_at DESC LIMIT ?"
        )
        params.append(int_limit)
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/data/discovery")
@app.get("/api/data/discovery-candidates")
def get_database_discovery(
    city: str = "",
    limit: int = Query(default=1000, ge=1, le=5000),
):
    """Retrieve discovery candidates and crawl diagnostics from SQLite, optionally filtered by desired location."""
    int_limit = getattr(limit, "default", limit)
    try:
        int_limit = int(int_limit)
    except (ValueError, TypeError):
        int_limit = 1000

    import sqlite3
    from app.config import DATABASE_PATH
    from export_db_to_excel import get_all_discovery_data
    conn = sqlite3.connect(DATABASE_PATH)
    try:
        headers, rows = get_all_discovery_data(conn)
        items = [dict(zip(headers, r)) for r in rows]
        clean_city = city.strip().lower()
        if clean_city:
            filtered = []
            for it in items:
                v_city = (it.get("verified_city") or "").lower()
                q = (it.get("discovery_query") or "").lower()
                if clean_city in v_city or clean_city in q:
                    filtered.append(it)
            return filtered[:int_limit]
        return items[:int_limit]
    finally:
        conn.close()


@app.get("/api/data/phone-leads")
def get_database_phone_leads(
    city: str = "",
    limit: int = Query(default=1000, ge=1, le=5000),
):
    """Retrieve verified leads that have available phone numbers from SQLite."""
    int_limit = getattr(limit, "default", limit)
    try:
        int_limit = int(int_limit)
    except (ValueError, TypeError):
        int_limit = 1000

    from app.services.persistence import get_companies_with_phone
    return get_companies_with_phone(city=city, limit=int_limit)


@app.get("/api/export/phone-leads")
def download_phone_leads_csv(city: str = ""):
    """Download CSV file containing verified leads with phone numbers, optionally filtered by location."""
    clean_city = city.strip()
    if clean_city:
        from app.services.exporter import export_csv
        from app.services.persistence import get_companies_with_phone
        leads = get_companies_with_phone(city=clean_city, limit=5000)
        slug = clean_city.lower().replace(" ", "_")
        out_path = DATA_DIR / f"{slug}_leads_with_phone.csv"
        export_csv(leads, out_path.name)
        return FileResponse(
            out_path,
            media_type="text/csv",
            filename=f"{slug}_leads_with_phone.csv",
        )

    csv_path = DATA_DIR / "companies_with_phone.csv"
    if not csv_path.exists():
        from export_db_to_excel import main as run_export
        run_export()
    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="No phone-verified leads export found.")
    return FileResponse(
        csv_path,
        media_type="text/csv",
        filename="dakini_leads_with_phone.csv",
    )


@app.get("/api/stats/phone")
def get_phone_coverage_stats():
    """Retrieve overall phone number coverage metrics across all discovered companies."""
    from app.services.persistence import get_phone_stats
    return get_phone_stats()


# =========================================================================
# CRM Integration REST Endpoints
# =========================================================================

@app.post("/api/crm/destinations")
def create_destination(payload: CRMDestinationCreate):
    """Register a new customer CRM endpoint for leads synchronization."""
    dest = save_crm_destination(
        destination_id=payload.destination_id,
        customer_name=payload.customer_name,
        crm_type=payload.crm_type,
        target_url=payload.target_url,
        api_key=payload.api_key or "",
        city_filter=payload.city_filter or "*",
        headers=payload.headers or {},
        field_mapping=payload.field_mapping or {},
        auto_sync=payload.auto_sync,
        is_active=payload.is_active,
    )
    return dest


@app.get("/api/crm/destinations")
def get_destinations(city: str = "", active_only: bool = False):
    """List all registered customer CRM destinations, optionally filtered by city."""
    return list_crm_destinations(city=city, active_only=active_only)


@app.get("/api/crm/destinations/{destination_id}")
def get_destination_by_id(destination_id: str):
    """Retrieve details of a registered CRM destination."""
    dest = get_crm_destination(destination_id)
    if not dest:
        raise HTTPException(status_code=404, detail=f"Destination '{destination_id}' not found.")
    return dest


@app.put("/api/crm/destinations/{destination_id}")
def update_destination(destination_id: str, payload: CRMDestinationUpdate):
    """Update settings or credentials for a registered CRM destination."""
    dest = get_crm_destination(destination_id)
    if not dest:
        raise HTTPException(status_code=404, detail=f"Destination '{destination_id}' not found.")
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    updated = update_crm_destination(destination_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Destination '{destination_id}' not found.")
    return updated


@app.delete("/api/crm/destinations/{destination_id}")
def delete_destination(destination_id: str):
    """Remove a customer CRM destination."""
    dest = get_crm_destination(destination_id)
    if not dest:
        raise HTTPException(status_code=404, detail=f"Destination '{destination_id}' not found.")
    deleted = delete_crm_destination(destination_id)
    return {"success": deleted, "destination_id": destination_id}


@app.post("/api/crm/export")
def export_leads_to_crm(request: CRMExportRequest):
    """Export leads to a specified destination ID or execute a dynamic one-off export."""
    if request.destination_id:
        return export_leads_to_destination(
            destination_id=request.destination_id,
            city=request.city,
            leads=request.leads,
            limit=request.limit,
            phone_only=request.phone_only,
            category=request.category,
            trigger_type="api_export",
        )
    elif request.target_url:
        return export_leads_dynamic(
            city=request.city,
            target_url=request.target_url,
            crm_type=request.crm_type or "webhook",
            api_key=request.api_key or "",
            headers=request.headers,
            field_mapping=request.field_mapping,
            leads=request.leads,
            limit=request.limit,
            phone_only=request.phone_only,
            category=request.category,
            trigger_type="api_dynamic",
        )
    elif request.city:
        return export_city_leads_to_all_destinations(
            city=request.city,
            leads=request.leads,
            limit=request.limit,
            phone_only=request.phone_only,
            category=request.category,
            trigger_type="api_broadcast",
        )
    else:
        raise HTTPException(
            status_code=400,
            detail="Either 'destination_id', 'target_url', or 'city' must be specified for CRM export.",
        )


@app.post("/api/crm/test")
def check_crm_connection(request: CRMTestConnectionRequest):
    """Test endpoint connectivity and authentication credentials with a ping payload."""
    return test_crm_connection(
        target_url=request.target_url,
        crm_type=request.crm_type,
        api_key=request.api_key or "",
        headers=request.headers,
        timeout=request.timeout,
    )


@app.get("/api/crm/logs")
def get_crm_logs(
    destination_id: str = "",
    city: str = "",
    limit: int = Query(default=50, ge=1, le=500),
):
    """Retrieve audit history and telemetry logs for CRM synchronization dispatches."""
    int_limit = getattr(limit, "default", limit)
    try:
        int_limit = int(int_limit)
    except (ValueError, TypeError):
        int_limit = 50
    return list_crm_export_logs(destination_id=destination_id or None, city=city or None, limit=int_limit)


# =========================================================================
# Webhook Streaming & Batch Deduplication Pipeline
# =========================================================================

@app.post("/api/webhook/stream-batch", response_model=WebhookStreamBatchResponse)
def stream_batch_to_webhook(request: WebhookStreamBatchRequest):
    """
    Deduplicate a stream of scraper items and dispatch immediate batches of size N
    to the target webhook URL with delivery validation.
    """
    summary = process_items_through_batch_pipeline(
        items=request.items,
        webhook_url=request.webhook_url,
        batch_size=request.batch_size,
        auto_flush=request.auto_flush,
    )
    delivery_results = summary.get("delivery_results", [])
    all_delivered = bool(delivery_results) and all(r.get("delivered", False) for r in delivery_results)
    return {
        "success": all_delivered if delivery_results else True,
        "target_webhook_url": summary.get("target_webhook_url", ""),
        "batch_size_N": summary.get("batch_size_N", request.batch_size),
        "total_received": summary.get("total_received", 0),
        "unique_accumulated": summary.get("unique_accumulated", 0),
        "duplicates_filtered": summary.get("duplicates_filtered", 0),
        "batches_dispatched": summary.get("batches_dispatched", 0),
        "pending_in_buffer": summary.get("pending_in_buffer", 0),
        "delivery_results": delivery_results,
    }


# =========================================================================
# Autonomous Multi-Locality Campaign & Worker Telemetry (Strategy A + B)
# =========================================================================

@app.post("/api/campaign/start")
def start_multi_locality_campaign(request: CampaignStartRequest):
    """Launch an autonomous multi-locality deep campaign across all city commercial clusters."""
    from app.services.persistence import reset_city_scrape_state
    reset_city_scrape_state(request.city, clear_companies=False)
    started = AUTONOMOUS_ENGINE.start_campaign(
        city=request.city,
        category=request.category,
        target_limit=request.target_limit,
        phone_required=request.phone_required,
        state=request.state,
        country=request.country,
        run_cde_top_n=request.run_cde_top_n,
        run_cde_async=getattr(request, "run_cde_async", False),
        icp_id=getattr(request, "icp_id", ""),
        icp_profile=getattr(request, "icp_profile", None),
        tenant_id=getattr(request, "tenant_id", "default"),
    )
    if not started:
        raise HTTPException(
            status_code=409,
            detail="A multi-locality campaign is already actively running. Check /api/campaign/status.",
        )
    return {
        "status": "started",
        "city": request.city,
        "category": request.category,
        "target_limit": request.target_limit,
        "message": f"Autonomous campaign started for {request.city}. Telemetry available at /api/campaign/status.",
    }


@app.get("/api/campaign/status")
def get_campaign_status():
    """Retrieve live progress telemetry for the active or most recent multi-locality campaign."""
    return AUTONOMOUS_ENGINE.get_campaign_status()


@app.post("/api/campaign/stop")
def stop_active_campaign():
    """Stop the running multi-locality campaign gracefully."""
    stopped = AUTONOMOUS_ENGINE.stop_campaign()
    return {"success": stopped, "status": "stopping" if stopped else "not_running"}


@app.get("/api/worker/status")
def get_worker_status():
    """Retrieve status of the continuous autonomous scraping worker."""
    return AUTONOMOUS_ENGINE.get_status()


@app.post("/api/worker/start")
def start_worker(interval_seconds: int = 45, default_limit: int = 25):
    """Start continuous autonomous scraping daemon."""
    started = AUTONOMOUS_ENGINE.start(interval_seconds=interval_seconds, default_limit=default_limit)
    return {"started": started, "status": AUTONOMOUS_ENGINE.get_status()}


@app.post("/api/worker/stop")
def stop_worker():
    """Stop continuous autonomous scraping daemon."""
    stopped = AUTONOMOUS_ENGINE.stop()
    return {"stopped": stopped, "status": AUTONOMOUS_ENGINE.get_status()}


# =========================================================================
# Runtime Environment & .env Configuration (UI-Configurable, Secret-Safe)
# =========================================================================


class EnvConfigUpdateRequest(BaseModel):
    updates: dict[str, Any] = Field(default_factory=dict)
    clear_keys: list[str] = Field(default_factory=list)


class GeminiTestRequest(BaseModel):
    api_key: Optional[str] = None
    model: Optional[str] = None


def _require_settings_access(request: Request) -> None:
    """Restrict .env configuration APIs to authenticated callers or loopback dev hosts."""
    cfg = get_email_settings()
    token = _extract_token(request)
    if cfg.outreach_api_key:
        if not token or not hmac.compare_digest(token, cfg.outreach_api_key):
            raise HTTPException(
                status_code=401,
                detail="Unauthorized: provide X-Outreach-API-Key or Bearer token to access environment settings.",
            )
        return
    if not _client_is_loopback(request) and not cfg.allow_local_unauth:
        raise HTTPException(
            status_code=403,
            detail="Remote access to .env configuration requires EMAIL_OUTREACH_API_KEY.",
        )


@app.get("/api/settings/env", dependencies=[Depends(_require_settings_access)], tags=["Configuration"])
def read_env_settings():
    """Return masked status and non-secret configuration values from .env and runtime."""
    return get_env_config_status()


@app.put("/api/settings/env", dependencies=[Depends(_require_settings_access)], tags=["Configuration"])
def save_env_settings(payload: EnvConfigUpdateRequest):
    """Validate and save allowlisted configuration changes to .env and hot-reload services."""
    try:
        return update_env_config(
            payload.updates,
            clear_keys=payload.clear_keys,
            cde_engine=get_cde_engine(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/settings/reload", dependencies=[Depends(_require_settings_access)], tags=["Configuration"])
def reload_env_settings():
    """Reload .env from disk into active modules and return refreshed configuration status."""
    info = reload_runtime_environment(cde_engine=get_cde_engine())
    status = get_env_config_status()
    status["warnings"] = info.get("warnings", [])
    return status


@app.post("/api/settings/test-gemini", dependencies=[Depends(_require_settings_access)], tags=["Configuration"])
def test_gemini_api_key(payload: Optional[GeminiTestRequest] = None):
    """Verify configured or candidate Gemini API key without logging or echoing credentials."""
    return test_gemini_connection(
        api_key=payload.api_key if payload else None,
        model=payload.model if payload else None,
    )


# =========================================================================
# AI-Powered Personalized Email Outreach Integration
# =========================================================================

app.include_router(
    build_email_router(get_email_service()),
    prefix="/api/email",
    tags=["Email Outreach"],
)

# =========================================================================
# Customer Discovery Engine (CDE) Integration
# =========================================================================

app.include_router(
    build_cde_router(get_cde_engine()),
    prefix="/api/cde",
    tags=["Customer Discovery Engine"],
)

if (CDE_FRONTEND_DIST / "assets").is_dir():
    app.mount(
        "/cde/assets",
        NoCacheStaticFiles(directory=CDE_FRONTEND_DIST / "assets"),
        name="cde-frontend-assets",
    )


@app.get("/cde", include_in_schema=False)
@app.get("/cde/", include_in_schema=False)
def cde_workbench_index():
    """Serve the built React Customer Discovery Engine UI."""
    index_file = CDE_FRONTEND_DIST / "index.html"
    if not index_file.is_file():
        raise HTTPException(
            status_code=503,
            detail="CDE Workbench frontend is not built yet. Run 'cd frontend && npm run build'.",
        )
    return FileResponse(
        index_file,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/cde/{full_path:path}", include_in_schema=False)
def cde_workbench_spa(full_path: str):
    """Serve static assets or SPA fallback under /cde."""
    if not CDE_FRONTEND_DIST.is_dir():
        raise HTTPException(
            status_code=503,
            detail="CDE Workbench frontend is not built yet. Run 'cd frontend && npm run build'.",
        )
    candidate = (CDE_FRONTEND_DIST / full_path).resolve()
    if full_path and candidate.is_file() and CDE_FRONTEND_DIST.resolve() in candidate.parents:
        return FileResponse(candidate)
    index_file = CDE_FRONTEND_DIST / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="CDE Workbench index.html not found.")
    return FileResponse(index_file)






