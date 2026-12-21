"""Supervisor / Orchestrator: a streamlined LangGraph state machine.

Graph:  START -> supervisor -> work -> supervisor -> ... -> END (COMPLETED)
Runs the 6 discovery stages sequentially (discovery -> research -> decision_makers -> qualification -> verification -> reporting).
Retries transient stage errors up to max_retries per stage; completes directly once all 6 stages finish.
"""
from __future__ import annotations

import inspect
import logging
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from app.logging_config import log_execution

logger = logging.getLogger("dakini.cde.supervisor")

from .agents.base import AgentContext, WorkingAgent
from .agents.decision_makers import DecisionMakerAgent
from .agents.discovery import DiscoveryAgent
from .agents.qualification import QualificationAgent
from .agents.reporting import ReportingAgent
from .agents.research import ResearchAgent
from .agents.verification import VerificationAgent
from .config import Settings
from .evidence import EvidenceStore, SourceUnavailable
from .icp import compute_icp_hash, is_sarvam_target, resolve_icp_profile
from .llm import LLMProvider, NullProvider
from .research_providers import get_research_provider
from .schemas import STAGE_SCHEMAS, STAGES, Attempt, Issue, StageState, WorkflowState
from .store import Store, _extract_score_and_tier


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class GraphState(TypedDict):
    wf: WorkflowState


def default_agents() -> dict[str, WorkingAgent]:
    agents = [
        DiscoveryAgent(),
        ResearchAgent(),
        DecisionMakerAgent(),
        QualificationAgent(),
        VerificationAgent(),
        ReportingAgent(),
    ]
    return {a.stage: a for a in agents}


class Engine:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        working: dict[str, WorkingAgent] | None = None,
        llm: LLMProvider | None = None,
        evidence: EvidenceStore | None = None,
    ):
        self.settings, self.db = settings, store
        self.working = {**default_agents(), **(working or {})}
        self.llm = llm or NullProvider()
        self._evidence_override = evidence
        self._evidence: dict[str, EvidenceStore] = {}
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cde-worker")
        self._rate_sem = threading.Semaphore(2)
        self._futures: dict[str, Future] = {}
        self.graph = self._build()

    # ---------------- helpers ----------------
    def _store_for(self, wf: WorkflowState) -> EvidenceStore:
        if wf.run_id not in self._evidence:
            if self._evidence_override is not None:
                self._evidence[wf.run_id] = self._evidence_override
            else:
                provider = get_research_provider(self.settings, override=wf.research_provider)
                sig = inspect.signature(provider.load)
                if "company_id" in sig.parameters:
                    self._evidence[wf.run_id] = provider.load(wf.company, wf.website, company_id=wf.company_id)
                else:
                    self._evidence[wf.run_id] = provider.load(wf.company, wf.website)
        return self._evidence[wf.run_id]

    def _ctx(self, wf: WorkflowState) -> AgentContext:
        prior = {s: st.approved_output for s, st in wf.stages.items() if st.approved_output is not None}
        return AgentContext(
            company=wf.company,
            website=wf.website,
            store=self._store_for(wf),
            settings=self.settings,
            llm=self.llm,
            prior=prior,
            city=wf.city,
            industry=wf.industry,
            company_id=wf.company_id,
            campaign_id=wf.campaign_id,
            icp_id=wf.icp_id,
            icp_profile=wf.icp_profile,
            tenant_id=wf.tenant_id,
        )

    def _sync_company_link(self, wf: WorkflowState) -> None:
        if not wf.company_id:
            return
        try:
            from app.services.persistence import get_company_by_id, update_company_cde_status
            score, tier = _extract_score_and_tier(wf)
            dm_out = wf.stages.get("decision_makers")
            cp, cr = "", ""
            if dm_out and dm_out.approved_output and dm_out.approved_output.get("people"):
                top_person = dm_out.approved_output["people"][0]
                cp = top_person.get("name", "")
                cr = top_person.get("title", "")
            ver_out = wf.stages.get("verification")
            conflicts = (
                len((ver_out.approved_output or {}).get("conflicts", []))
                if ver_out and ver_out.approved_output
                else 0
            )
            update_company_cde_status(
                company_id=wf.company_id,
                run_id=wf.run_id,
                bda_status=wf.status,
                score=score,
                tier=tier,
                contact_person=cp,
                contact_role=cr,
                open_conflicts_count=conflicts,
                db_path=self.settings.dakini_db_path,
            )
            comp = get_company_by_id(wf.company_id, db_path=self.settings.dakini_db_path)
            if comp:
                wf.unified_priority_score = comp.get("unified_priority_score")
                wf.priority_band = comp.get("priority_band", "")
        except Exception:
            pass

    def _ev(self, wf: WorkflowState, type_: str, stage: str | None = None, agent: str | None = None, **kw) -> None:
        self.db.event(wf.run_id, type_, stage, agent, **kw)

    def _halt_failed(self, wf: WorkflowState, stage: str, reason: str, issues: list[Issue]) -> None:
        st = wf.stages[stage]
        st.status, st.phase, st.failure_reason = "FAILED", "DONE", reason
        wf.status = "FAILED"
        wf.open_issues = issues
        wf.route = "end"
        self._ev(wf, "STAGE_FAILED", stage, reason=reason, issues=[i.model_dump() for i in issues])
        self._ev(wf, "RUN_FAILED", stage, message=f"Stage {stage} failed: {reason}")

    def _advance(self, wf: WorkflowState) -> None:
        nxt = next((s for s in STAGES if wf.stages[s].status != "COMPLETED"), None)
        if nxt is None:
            wf.current_stage = None
            wf.status = "COMPLETED"
            wf.route = "end"
            wf.open_issues = []
            self._ev(wf, "RUN_COMPLETED")
        else:
            wf.current_stage, wf.route = nxt, "work"
            wf.stages[nxt].status, wf.stages[nxt].phase = "IN_PROGRESS", "WORK"

    # ---------------- graph nodes ----------------
    def n_supervisor(self, state: GraphState) -> GraphState:
        wf = state["wf"]
        if wf.status != "RUNNING":
            wf.route = "end"
        elif wf.route == "start":
            log_execution(
                logger,
                "CDE_RUN_STARTED",
                f"Starting 6-stage CDE run for {wf.company}",
                run_id=wf.run_id,
                company=wf.company,
                website=wf.website,
                llm_provider=self.llm.name,
            )
            self._ev(wf, "RUN_STARTED", company=wf.company, website=wf.website, instruction=wf.instruction, company_id=wf.company_id)
            try:
                self._store_for(wf)
            except SourceUnavailable as e:
                wf.status, wf.route = "FAILED", "end"
                wf.open_issues = [Issue(code="SOURCE_UNAVAILABLE", severity="critical", message=str(e))]
                self._ev(wf, "SOURCE_UNAVAILABLE", reason=str(e))
                self._ev(wf, "RUN_FAILED", message=f"Research provider unavailable: {e}")
                self.db.save(wf)
                return {"wf": wf}
            self._advance(wf)
        elif wf.route == "work_done":
            self._decide(wf)
        self.db.save(wf)
        return {"wf": wf}

    def _decide(self, wf: WorkflowState) -> None:
        if wf.current_stage is None:
            return
        st = wf.stages[wf.current_stage]
        att = st.attempts[-1]
        used = len(st.attempts) - st.cycle_start
        if st.phase == "DONE":
            return
        if att.error:
            fb = [Issue(code="AGENT_ERROR", severity="critical", message=att.error)]
            if used <= st.max_retries:
                st.pending_feedback, st.phase, wf.route = fb, "WORK", "work"
                self._ev(wf, "RETRY_SCHEDULED", st.name, reason="agent_error", attempt=used + 1)
            else:
                self._halt_failed(wf, st.name, f"Working agent failed {used} time(s): {att.error}", fb)
            return

        st.status, st.phase, st.approved_output, st.pending_feedback = "COMPLETED", "DONE", att.output, []
        self._ev(wf, "STAGE_COMPLETED", st.name, attempts=used)
        self._advance(wf)

    def n_work(self, state: GraphState) -> GraphState:
        wf = state["wf"]
        st = wf.stages[wf.current_stage]  # type: ignore[index]
        agent = self.working[st.name]
        att = Attempt(n=len(st.attempts) + 1, started_at=_utcnow())
        log_execution(
            logger,
            "CDE_STAGE_STARTED",
            f"CDE stage '{st.name}' started for {wf.company}",
            run_id=wf.run_id,
            stage=st.name,
            agent=agent.name,
            attempt=att.n,
        )
        self._ev(wf, "WORK_STARTED", st.name, agent.name, attempt=att.n)
        t0 = time.perf_counter()
        try:
            out = agent.run(self._ctx(wf), st.pending_feedback)
            raw = out.model_dump(mode="json") if isinstance(out, BaseModel) else dict(out)
            validated = STAGE_SCHEMAS[st.name].model_validate(raw)
            att.output = validated.model_dump(mode="json")
        except Exception as e:  # noqa: BLE001 - capture execution or schema failures cleanly
            att.error = f"{type(e).__name__}: {e}"
        att.work_seconds = round(time.perf_counter() - t0, 4)
        st.attempts.append(att)
        log_execution(
            logger,
            "CDE_STAGE_FINISHED",
            f"CDE stage '{st.name}' {'failed' if att.error else 'completed'} for {wf.company}",
            level=logging.WARNING if att.error else logging.INFO,
            run_id=wf.run_id,
            stage=st.name,
            agent=agent.name,
            attempt=att.n,
            duration_ms=round(att.work_seconds * 1000.0, 1),
            error=att.error,
        )
        self._ev(wf, "WORK_FINISHED", st.name, agent.name, attempt=att.n, error=att.error, seconds=att.work_seconds)
        wf.route = "work_done"
        self.db.save(wf)
        return {"wf": wf}

    # ---------------- graph wiring ----------------
    def _build(self):
        g = StateGraph(GraphState)
        g.add_node("supervisor", self.n_supervisor)
        g.add_node("work", self.n_work)
        g.add_edge(START, "supervisor")
        g.add_conditional_edges(
            "supervisor",
            lambda s: "work" if s["wf"].route == "work" else "end",
            {"work": "work", "end": END},
        )
        g.add_edge("work", "supervisor")
        return g.compile()

    # ---------------- public API ----------------
    def _run_graph(self, wf: WorkflowState) -> WorkflowState:
        limit = 20 * (len(STAGES) * (2 + max(self.settings.default_max_retries, *self.settings.max_retries.values(), 0) * 2) + 10)
        c0, in0, out0 = self.llm.usage.calls, self.llm.usage.input_tokens, self.llm.usage.output_tokens
        with self._rate_sem:
            out = self.graph.invoke({"wf": wf}, {"recursion_limit": limit})
        final_wf = out["wf"]
        dc = max(0, self.llm.usage.calls - c0)
        din = max(0, self.llm.usage.input_tokens - in0)
        dout = max(0, self.llm.usage.output_tokens - out0)
        final_wf.llm_calls += dc
        final_wf.llm_input_tokens += din
        final_wf.llm_output_tokens += dout
        if self.settings.price_in_per_mtok or self.settings.price_out_per_mtok:
            final_wf.estimated_cost_usd = round(
                (
                    final_wf.llm_input_tokens * self.settings.price_in_per_mtok
                    + final_wf.llm_output_tokens * self.settings.price_out_per_mtok
                )
                / 1_000_000,
                6,
            )
        self._sync_company_link(final_wf)
        self.db.save(final_wf)
        log_execution(
            logger,
            "CDE_RUN_FINISHED",
            f"CDE run {final_wf.run_id} finished with status={final_wf.status} for {final_wf.company}",
            level=logging.WARNING if final_wf.status != "COMPLETED" else logging.INFO,
            run_id=final_wf.run_id,
            company=final_wf.company,
            status=final_wf.status,
            llm_calls=dc,
            tokens_in=din,
            tokens_out=dout,
        )
        return final_wf

    def _run_background(self, run_id: str) -> None:
        wf = self.db.load(run_id)
        if wf is None:
            return
        try:
            self._run_graph(wf)
        except Exception as exc:  # noqa: BLE001
            wf.status = "FAILED"
            wf.route = "end"
            wf.open_issues = [Issue(code="BACKGROUND_WORKER_ERROR", severity="critical", message=f"{type(exc).__name__}: {exc}")]
            self._ev(wf, "RUN_FAILED", message=str(exc))
            self._sync_company_link(wf)
            self.db.save(wf)

    def wait_for_run(self, run_id: str, timeout: float = 15.0) -> WorkflowState | None:
        fut = self._futures.get(run_id)
        if fut is not None:
            fut.result(timeout=timeout)
        return self.db.load(run_id)

    def start(
        self,
        company: str,
        website: str,
        instruction: str = "",
        run_id: str | None = None,
        company_id: str = "",
        city: str = "",
        industry: str = "",
        research_provider: str = "",
        campaign_id: str = "",
        icp_id: str = "",
        icp_profile: dict[str, Any] | None = None,
        tenant_id: str = "default",
        async_mode: bool = False,
        force_refresh: bool = False,
    ) -> WorkflowState:
        resolved_icp_dict = dict(icp_profile or {})
        if icp_id and not resolved_icp_dict:
            try:
                from app.services.persistence import get_campaign_icp
                loaded_icp = get_campaign_icp(icp_id=icp_id, db_path=self.settings.dakini_db_path)
                if loaded_icp:
                    resolved_icp_dict = loaded_icp
            except Exception:
                pass

        prof_obj, _, _ = resolve_icp_profile(
            company=company,
            website=website,
            industry=industry,
            city=city,
            icp_override=resolved_icp_dict or None,
        )
        stored_icp = (
            prof_obj.model_dump()
            if (resolved_icp_dict or not is_sarvam_target(company, website))
            else {}
        )
        icp_hash = compute_icp_hash(stored_icp) if stored_icp else "sarvam_default"
        clean_tenant = (tenant_id or "default").strip() or "default"

        if not force_refresh and run_id is None and (company_id or website):
            existing = self.db.find_latest_run(
                company_id=company_id,
                website=website,
                icp_hash=icp_hash if stored_icp else "",
                tenant_id=clean_tenant,
            )
            if existing is not None:
                existing._deduplicated = True
                return existing

        wf = WorkflowState(
            run_id=run_id or uuid.uuid4().hex[:12],
            company=company,
            website=website,
            instruction=instruction,
            company_id=company_id,
            city=city,
            industry=industry,
            research_provider=research_provider,
            campaign_id=campaign_id,
            icp_id=icp_id or prof_obj.icp_id,
            icp_hash=icp_hash,
            icp_profile=stored_icp,
            tenant_id=clean_tenant,
        )
        for s in STAGES:
            wf.stages[s] = StageState(name=s, max_retries=self.settings.retries_for(s))
        self.db.save(wf)
        if async_mode:
            self._ev(wf, "RUN_QUEUED", company=wf.company, campaign_id=wf.campaign_id, icp_id=wf.icp_id)
            self._futures[wf.run_id] = self._executor.submit(self._run_background, wf.run_id)
            return wf
        return self._run_graph(wf)

    def resume(self, run_id: str) -> WorkflowState:
        wf = self.db.load(run_id)
        if wf is None:
            raise KeyError(run_id)
        return self._run_graph(wf) if wf.status == "RUNNING" else wf
