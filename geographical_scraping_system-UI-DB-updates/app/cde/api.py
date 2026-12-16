"""FastAPI surface for the Customer Discovery Engine & BDA Governance Workbench."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.services.persistence import (
    get_campaign_icp,
    list_campaign_icps,
    list_companies_for_cde,
    save_campaign_icp,
)

from .config import Settings
from .evidence import SourceUnavailable
from .hitl import ApprovalRequired, build_dakini_action_gate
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
from .schemas import BDADecision, WorkflowState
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


class DecisionRequest(BaseModel):
    decision: str
    actor: str
    comments: str = ""
    rework_stage: str | None = None
    next_step_decisions: dict[str, bool] = {}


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
        "stages_approved": sum(1 for st in wf.stages.values() if st.status == "APPROVED"),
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
        "bda_cycles": wf.bda_cycles,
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
            "failed_stages": {k: v.failure_reason for k, v in wf.stages.items() if v.status in ("FAILED", "NEEDS_HUMAN_REVIEW")},
            "final_review": wf.final_review,
        }

    @router.get("/runs/{run_id}/report")
    def report(run_id: str):
        wf = load(run_id)
        if wf.status not in ("AWAITING_BDA", "APPROVED_BY_BDA", "REJECTED_BY_BDA"):
            raise HTTPException(409, f"Report is only released after Final Action Review passes (run is {wf.status}).")
        return {
            "markdown": wf.stages["reporting"].approved_output["markdown"],
            "status": wf.status,
            "next_steps": wf.stages["reporting"].approved_output["next_steps"],
        }

    @router.post("/runs/{run_id}/bda-decision")
    def decide(run_id: str, req: DecisionRequest):
        load(run_id)
        try:
            wf = engine.submit_bda_decision(run_id, BDADecision(**req.model_dump()))
        except ValueError as e:
            raise HTTPException(409, str(e))
        except Exception as e:  # pydantic validation of decision value
            raise HTTPException(422, str(e))
        return {"run_id": wf.run_id, "status": wf.status}

    @router.post("/runs/{run_id}/actions/{step_id}")
    def execute_action(run_id: str, step_id: str, actor: str = "BDA Lead"):
        wf = load(run_id)
        gate = build_dakini_action_gate(engine.settings.dakini_db_path)
        try:
            message = gate.execute(wf, step_id, actor)
        except ApprovalRequired as exc:
            raise HTTPException(409, str(exc)) from exc
        rec = {
            "step_id": step_id,
            "actor": actor,
            "message": message,
            "executed_at": datetime.now(timezone.utc).isoformat(),
        }
        wf.executed_actions.append(rec)
        engine.db.save(wf)
        engine.db.event(wf.run_id, "ACTION_EXECUTED", agent="action_gate", **rec)
        return {"success": True, **rec, "executed_actions": wf.executed_actions}

    @router.get("/runs/{run_id}/metrics")
    def metrics(run_id: str):
        wf = load(run_id)
        try:
            ctx = engine._ctx(wf)
        except SourceUnavailable as e:
            raise HTTPException(409, str(e))
        return compute_metrics(wf, engine.db.events(run_id), ctx, engine.llm.usage)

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
