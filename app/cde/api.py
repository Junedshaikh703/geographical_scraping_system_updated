"""FastAPI surface for the Customer Discovery Engine."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.services.persistence import (
    clear_discovered_clients,
    delete_discovered_client,
    get_campaign_icp,
    list_campaign_icps,
    list_companies_for_cde,
    list_discovered_clients,
    save_campaign_icp,
)

from .client_discovery import discover_company_clients, enrich_discovered_client

from .config import Settings
from .crm_sync import sync_run_to_crm
from .evidence import SourceUnavailable
from .icp import (
    CRITERIA_WEIGHTS,
    GENERAL_ICP_CAPABILITIES,
    GENERAL_ICP_DESCRIPTION,
    GENERAL_ICP_NAME,
    ICP_CAPABILITIES,
    ICP_DESCRIPTION,
    ICP_NAME,
    TIERS,
)
from .llm import get_llm
from .metrics import compute_metrics
from .schemas import WorkflowState
from .store import Store
from .supervisor import Engine


class StartRequest(BaseModel):
    company: str = "Sarvam AI"
    website: str = "https://www.sarvam.ai/"
    instruction: str = ""
    company_id: str = ""
    city: str = ""
    industry: str = ""
    research_provider: str = ""
    campaign_id: str = ""
    icp_id: str = ""
    icp_profile: dict[str, Any] | None = None
    tenant_id: str = "default"
    async_mode: bool = False
    force_refresh: bool = False


class BatchStartRequest(BaseModel):
    city: str = ""
    category: str = ""
    limit: int = Field(default=3, ge=1, le=20)
    company_ids: list[str] = Field(default_factory=list)
    instruction: str = ""
    campaign_id: str = ""
    icp_id: str = ""
    icp_profile: dict[str, Any] | None = None
    tenant_id: str = "default"
    async_mode: bool = False
    force_refresh: bool = False


class CampaignICPCreate(BaseModel):
    icp_id: str = ""
    campaign_id: str = ""
    icp_name: str
    description: str = ""
    industry_category: str = ""
    target_cities: list[str] = Field(default_factory=list)
    target_localities: list[str] = Field(default_factory=list)
    target_offerings: list[str] = Field(default_factory=list)
    required_signals: list[str] = Field(default_factory=list)
    exclusion_signals: list[str] = Field(default_factory=list)
    criteria_weights: dict[str, int] = Field(default_factory=dict)
    tenant_id: str = "default"


class ClientDiscoverRequest(BaseModel):
    company: str
    website: str
    company_id: str = ""
    parent_cde_run_id: str = ""
    max_pages: int = Field(default=8, ge=1, le=15)
    use_llm: bool = True
    tenant_id: str = "default"


class ClientEnrichRequest(BaseModel):
    website_override: str = ""
    city: str = ""
    industry: str = ""
    run_cde: bool = False


def _run_summary(wf: WorkflowState) -> dict[str, Any]:
    rep = wf.stages.get("reporting")
    qual = wf.stages.get("qualification")
    rep_out = rep.approved_output if rep and rep.approved_output else {}
    qual_out = qual.approved_output if qual and qual.approved_output else {}
    return {
        "run_id": wf.run_id,
        "company_id": wf.company_id,
        "company": wf.company,
        "website": wf.website,
        "city": wf.city,
        "industry": wf.industry,
        "research_provider": wf.research_provider,
        "campaign_id": wf.campaign_id,
        "icp_id": wf.icp_id,
        "icp_hash": wf.icp_hash,
        "tenant_id": wf.tenant_id,
        "instruction": wf.instruction,
        "status": wf.status,
        "current_stage": wf.current_stage,
        "created_at": wf.created_at.isoformat(),
        "stages_completed": sum(1 for st in wf.stages.values() if st.status == "COMPLETED"),
        "total_stages": len(wf.stages),
        "reported_score": rep_out.get("reported_score") if rep_out else qual_out.get("total_score"),
        "reported_tier": rep_out.get("reported_tier") if rep_out else qual_out.get("tier"),
        "unified_priority_score": wf.unified_priority_score,
        "priority_band": wf.priority_band,
        "llm_calls": wf.llm_calls,
        "llm_input_tokens": wf.llm_input_tokens,
        "llm_output_tokens": wf.llm_output_tokens,
        "estimated_cost_usd": wf.estimated_cost_usd,
        "open_issues_count": len(wf.open_issues),
        "executed_actions": wf.executed_actions,
        "deduplicated": getattr(wf, "_deduplicated", False),
    }


def _available_corpora(corpus_dir: str) -> list[str]:
    p = Path(corpus_dir)
    if not p.exists():
        return []
    return sorted(d.name for d in p.iterdir() if d.is_dir())


def build_cde_router(engine: Engine) -> APIRouter:
    """Build an APIRouter containing all Customer Discovery Engine endpoints."""
    router = APIRouter()

    def load(run_id: str) -> WorkflowState:
        wf = engine.db.load(run_id)
        if wf is None:
            raise HTTPException(404, "run not found")
        return wf

    @router.get("/health")
    def health():
        return {
            "status": "ok",
            "llm_provider": engine.llm.name,
            "research_provider": engine.settings.research_provider,
            "available_corpora": _available_corpora(engine.settings.corpus_dir),
        }

    @router.get("/icp")
    def icp_info():
        return {
            "name": GENERAL_ICP_NAME if engine.settings.research_provider in ("auto", "dakini_crawler") else ICP_NAME,
            "description": GENERAL_ICP_DESCRIPTION if engine.settings.research_provider in ("auto", "dakini_crawler") else ICP_DESCRIPTION,
            "capabilities": GENERAL_ICP_CAPABILITIES if engine.settings.research_provider in ("auto", "dakini_crawler") else ICP_CAPABILITIES,
            "criteria_weights": CRITERIA_WEIGHTS,
            "tiers": [{"threshold": t, "name": n} for t, n in TIERS],
            "sarvam_icp": {"name": ICP_NAME, "description": ICP_DESCRIPTION, "capabilities": ICP_CAPABILITIES},
            "general_icp": {"name": GENERAL_ICP_NAME, "description": GENERAL_ICP_DESCRIPTION, "capabilities": GENERAL_ICP_CAPABILITIES},
        }

    @router.get("/icps")
    def list_icps(tenant_id: str = ""):
        return list_campaign_icps(tenant_id=tenant_id, db_path=engine.settings.dakini_db_path)

    @router.post("/icps")
    def create_or_update_icp(req: CampaignICPCreate):
        if req.criteria_weights:
            if set(req.criteria_weights.keys()) != set(CRITERIA_WEIGHTS.keys()) or round(sum(req.criteria_weights.values())) != 100:
                raise HTTPException(
                    422,
                    f"criteria_weights must contain {sorted(CRITERIA_WEIGHTS.keys())} summing to 100.",
                )
        return save_campaign_icp(req.model_dump(), db_path=engine.settings.dakini_db_path)

    @router.get("/companies")
    def list_scraped_companies(
        city: str = "",
        search: str = "",
        campaign_id: str = "",
        tenant_id: str = "",
        limit: int = Query(default=100, ge=1, le=500),
    ):
        return list_companies_for_cde(
            city=city,
            search=search,
            campaign_id=campaign_id,
            tenant_id=tenant_id,
            limit=limit,
            db_path=engine.settings.dakini_db_path,
        )

    @router.get("/runs")
    def list_runs(company_id: str = "", campaign_id: str = "", tenant_id: str = ""):
        return [
            _run_summary(wf)
            for wf in engine.db.list_runs(
                company_id=company_id or None,
                campaign_id=campaign_id or None,
                tenant_id=tenant_id or None,
            )
        ]

    @router.post("/runs")
    def start(req: StartRequest):
        wf = engine.start(
            req.company,
            req.website,
            req.instruction,
            company_id=req.company_id,
            city=req.city,
            industry=req.industry,
            research_provider=req.research_provider,
            campaign_id=req.campaign_id,
            icp_id=req.icp_id,
            icp_profile=req.icp_profile,
            tenant_id=req.tenant_id,
            async_mode=req.async_mode,
            force_refresh=req.force_refresh,
        )
        return _run_summary(wf)

    @router.post("/batch")
    def start_batch(req: BatchStartRequest):
        if req.company_ids:
            from app.services.persistence import get_company_by_id
            targets = [c for cid in req.company_ids if (c := get_company_by_id(cid, db_path=engine.settings.dakini_db_path))]
        else:
            targets = list_companies_for_cde(
                city=req.city,
                campaign_id=req.campaign_id,
                tenant_id=req.tenant_id,
                limit=req.limit,
                db_path=engine.settings.dakini_db_path,
            )

        results = []
        for comp in targets[: req.limit]:
            if not comp.get("website"):
                continue
            wf = engine.start(
                company=comp.get("company_name") or "Unknown",
                website=comp["website"],
                instruction=req.instruction or f"Deep B2B customer discovery for {comp.get('company_name')} ({comp.get('city', '')}).",
                company_id=comp.get("company_id", ""),
                city=comp.get("city", ""),
                industry=comp.get("industry_category", ""),
                campaign_id=req.campaign_id,
                icp_id=req.icp_id,
                icp_profile=req.icp_profile,
                tenant_id=req.tenant_id,
                async_mode=req.async_mode,
                force_refresh=req.force_refresh,
            )
            results.append(_run_summary(wf))
        return {"count": len(results), "runs": results}

    @router.get("/runs/{run_id}")
    def status(run_id: str):
        wf = load(run_id)
        return {
            "run_id": wf.run_id,
            "company_id": wf.company_id,
            "company": wf.company,
            "website": wf.website,
            "city": wf.city,
            "industry": wf.industry,
            "research_provider": wf.research_provider,
            "instruction": wf.instruction,
            "created_at": wf.created_at.isoformat(),
            "status": wf.status,
            "current_stage": wf.current_stage,
            "stages": {
                k: {
                    "status": v.status,
                    "attempts": len(v.attempts),
                    "max_retries": v.max_retries,
                    "failure_reason": v.failure_reason,
                }
                for k, v in wf.stages.items()
            },
            "open_issues": [i.model_dump() for i in wf.open_issues],
            "executed_actions": wf.executed_actions,
        }

    @router.get("/runs/{run_id}/detail")
    def detail(run_id: str):
        return load(run_id).model_dump(mode="json")

    @router.get("/runs/{run_id}/evidence")
    def evidence(run_id: str):
        wf = load(run_id)
        try:
            store = engine._store_for(wf)
        except SourceUnavailable as e:
            return {"docs": [], "unavailable": {}, "error": str(e)}
        return {"docs": [d.model_dump(mode="json") for d in store.docs.values()], "unavailable": store.unavailable}

    @router.get("/runs/{run_id}/trace")
    def trace(run_id: str):
        load(run_id)
        return engine.db.events(run_id)

    @router.get("/runs/{run_id}/issues")
    def issues(run_id: str):
        wf = load(run_id)
        return {
            "status": wf.status,
            "open_issues": [i.model_dump() for i in wf.open_issues],
            "failed_stages": {k: v.failure_reason for k, v in wf.stages.items() if v.status == "FAILED"},
        }

    @router.get("/runs/{run_id}/report")
    def report(run_id: str):
        wf = load(run_id)
        rep = wf.stages.get("reporting")
        if wf.status != "COMPLETED" or not rep or not rep.approved_output:
            raise HTTPException(409, f"Report is not available yet (run is {wf.status}).")
        return {
            "markdown": rep.approved_output["markdown"],
            "status": wf.status,
            "next_steps": rep.approved_output["next_steps"],
        }

    @router.post("/runs/{run_id}/sync-crm")
    def sync_crm(run_id: str):
        wf = load(run_id)
        if wf.status != "COMPLETED":
            raise HTTPException(409, f"Run must be COMPLETED before syncing to CRM (run is {wf.status}).")
        message = sync_run_to_crm(wf, engine.settings.dakini_db_path)
        rec = {
            "step_id": "NS-CRM",
            "actor": "direct_sync",
            "message": message,
            "executed_at": datetime.now(timezone.utc).isoformat(),
        }
        wf.executed_actions.append(rec)
        engine.db.save(wf)
        engine.db.event(wf.run_id, "CRM_SYNCED", agent="crm_sync", **rec)
        return {"success": True, **rec, "executed_actions": wf.executed_actions}

    @router.get("/runs/{run_id}/metrics")
    def metrics(run_id: str):
        wf = load(run_id)
        try:
            ctx = engine._ctx(wf)
        except SourceUnavailable as e:
            raise HTTPException(409, str(e))
        return compute_metrics(wf, engine.db.events(run_id), ctx, engine.llm.usage)

    # ---------------- Client Discovery Flow ----------------
    @router.post("/clients/discover")
    def discover_clients(req: ClientDiscoverRequest):
        try:
            return discover_company_clients(
                company=req.company,
                website=req.website,
                company_id=req.company_id,
                parent_cde_run_id=req.parent_cde_run_id,
                max_pages=req.max_pages,
                use_llm=req.use_llm,
                llm=engine.llm,
                tenant_id=req.tenant_id,
                db_path=engine.settings.dakini_db_path,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/clients")
    def get_clients(
        parent_company_id: str = "",
        parent_cde_run_id: str = "",
        parent_website: str = "",
        search: str = "",
        tenant_id: str = "",
        limit: int = Query(default=200, ge=1, le=1000),
    ):
        return list_discovered_clients(
            parent_company_id=parent_company_id,
            parent_cde_run_id=parent_cde_run_id,
            parent_website=parent_website,
            search=search,
            tenant_id=tenant_id,
            limit=limit,
            db_path=engine.settings.dakini_db_path,
        )

    @router.get("/clients/export")
    def export_clients_csv(
        parent_company_id: str = "",
        parent_cde_run_id: str = "",
        parent_website: str = "",
        tenant_id: str = "",
    ):
        rows = list_discovered_clients(
            parent_company_id=parent_company_id,
            parent_cde_run_id=parent_cde_run_id,
            parent_website=parent_website,
            tenant_id=tenant_id,
            limit=1000,
            db_path=engine.settings.dakini_db_path,
        )
        fields = [
            "client_id", "parent_company_name", "parent_website", "client_name",
            "client_website", "client_industry", "service_provided", "relationship_type",
            "evidence_type", "evidence_url", "evidence_snippet", "confidence",
            "extraction_method", "enrichment_status", "client_phone", "client_email",
            "client_city", "client_contact_person", "client_contact_role",
            "client_company_id", "client_cde_run_id", "discovered_at",
        ]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
        return Response(
            content="\ufeff" + buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="discovered_clients.csv"'},
        )

    @router.post("/clients/{client_id}/enrich")
    def enrich_client(client_id: str, req: ClientEnrichRequest):
        try:
            return enrich_discovered_client(
                client_id=client_id,
                website_override=req.website_override,
                city=req.city,
                industry=req.industry,
                run_cde=req.run_cde,
                cde_engine=engine,
                db_path=engine.settings.dakini_db_path,
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    @router.delete("/clients/{client_id}")
    def remove_client(client_id: str):
        deleted = delete_discovered_client(client_id, db_path=engine.settings.dakini_db_path)
        if not deleted:
            raise HTTPException(404, "client not found")
        return {"deleted": True, "client_id": client_id}

    @router.delete("/clients")
    def clear_clients(parent_website: str = "", tenant_id: str = ""):
        count = clear_discovered_clients(
            parent_website=parent_website,
            tenant_id=tenant_id,
            db_path=engine.settings.dakini_db_path,
        )
        return {"deleted_count": count}

    return router


def create_app(engine: Engine | None = None, frontend_dist: Path | None = None) -> FastAPI:
    if engine is None:
        s = Settings()
        engine = Engine(s, Store(s.database_url, s.runs_dir), llm=get_llm(s))
    app = FastAPI(title="Customer Discovery Engine", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.engine = engine

    router = build_cde_router(engine)
    app.include_router(router)
    app.include_router(router, prefix="/api", include_in_schema=False)

    dist = frontend_dist or (Path(__file__).resolve().parents[2] / "frontend" / "dist")
    if dist.is_dir() and (dist / "index.html").is_file():
        assets_dir = dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

        @app.get("/", include_in_schema=False)
        def serve_index():
            return FileResponse(dist / "index.html")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            candidate = dist / full_path
            if full_path and candidate.is_file() and dist in candidate.resolve().parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


def app_factory() -> FastAPI:  # uvicorn --factory cde.api:app_factory
    return create_app()
