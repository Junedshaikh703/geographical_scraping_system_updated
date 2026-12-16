"""Supervisor / Orchestrator: a LangGraph state machine.

Graph:  supervisor -> work -> supervisor -> review -> supervisor -> ... -> final_review -> supervisor -> END (paused at AWAITING_BDA)
The supervisor node is the ONLY place that routes. It never accepts an output that its dedicated reviewer has not APPROVED.
Retry limits are per stage; exhausting them marks the stage NEEDS_HUMAN_REVIEW (or FAILED if the agent never produced output)
and halts the run with the unresolved issues preserved for the BDA.
"""
from __future__ import annotations

import inspect
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from .agents.base import AgentContext, ReviewAgent, WorkingAgent
from .agents.decision_makers import DecisionMakerAgent, DecisionMakerReviewAgent
from .agents.discovery import DiscoveryAgent, DiscoveryReviewAgent
from .agents.final_review import FinalActionReviewAgent
from .agents.qualification import QualificationAgent, QualificationReviewAgent
from .agents.reporting import ReportingAgent, ReportingReviewAgent
from .agents.research import ResearchAgent, ResearchReviewAgent
from .agents.verification import VerificationAgent, VerificationReviewAgent
from .config import Settings
from .evidence import EvidenceStore, SourceUnavailable
from .icp import compute_icp_hash, is_sarvam_target, resolve_icp_profile
from .llm import LLMProvider, NullProvider
from .research_providers import get_research_provider
from .schemas import STAGES, Attempt, BDADecision, Decision, Issue, StageState, WorkflowState
from .store import Store, _extract_score_and_tier


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class GraphState(TypedDict):
    wf: WorkflowState


def default_agents() -> tuple[dict[str, WorkingAgent], dict[str, ReviewAgent]]:
    w = [DiscoveryAgent(), ResearchAgent(), DecisionMakerAgent(), QualificationAgent(), VerificationAgent(), ReportingAgent()]
    r = [DiscoveryReviewAgent(), ResearchReviewAgent(), DecisionMakerReviewAgent(), QualificationReviewAgent(), VerificationReviewAgent(), ReportingReviewAgent()]
    return {a.stage: a for a in w}, {a.stage: a for a in r}


class Engine:
    def __init__(self, settings: Settings, store: Store, working: dict[str, WorkingAgent] | None = None,
                 reviewers: dict[str, ReviewAgent] | None = None, final_reviewer: FinalActionReviewAgent | None = None,
                 llm: LLMProvider | None = None, evidence: EvidenceStore | None = None):
        self.settings, self.db = settings, store
        dw, dr = default_agents()
        self.working = {**dw, **(working or {})}
        self.reviewers = {**dr, **(reviewers or {})}
        self.final = final_reviewer or FinalActionReviewAgent()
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
        fb = wf.bda_decisions[-1].comments if wf.bda_decisions and wf.bda_decisions[-1].decision == "REQUEST_MODIFICATIONS" else ""
        return AgentContext(
            company=wf.company,
            website=wf.website,
            store=self._store_for(wf),
            settings=self.settings,
            llm=self.llm,
            prior=prior,
            bda_feedback=fb,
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

    def _halt(self, wf: WorkflowState, stage: str, status: str, reason: str, issues: list[Issue]) -> None:
        st = wf.stages[stage]
        st.status, st.phase, st.failure_reason = status, "DONE", reason  # type: ignore[assignment]
        wf.status = "FAILED" if status == "FAILED" else "NEEDS_HUMAN_REVIEW"
        wf.open_issues = issues
        wf.route = "end"
        self._ev(wf, "STAGE_HALTED", stage, status=status, reason=reason, issues=[i.model_dump() for i in issues])
        self._ev(wf, "SUPERVISOR_NOTIFIED", stage, message=f"Stage {stage} {status}: {reason}")

    def _advance(self, wf: WorkflowState) -> None:
        nxt = next((s for s in STAGES if wf.stages[s].status != "APPROVED"), None)
        if nxt is None:
            wf.current_stage, wf.route = None, "final_review"
        else:
            wf.current_stage, wf.route = nxt, "work"
            wf.stages[nxt].status, wf.stages[nxt].phase = "IN_PROGRESS", "WORK"

    # ---------------- graph nodes ----------------
    def n_supervisor(self, state: GraphState) -> GraphState:
        wf = state["wf"]
        if wf.status != "RUNNING":
            wf.route = "end"
        elif wf.route == "start":
            self._ev(wf, "RUN_STARTED", company=wf.company, website=wf.website, instruction=wf.instruction, company_id=wf.company_id)
            try:
                self._store_for(wf)
            except SourceUnavailable as e:
                wf.status, wf.route = "FAILED", "end"
                wf.open_issues = [Issue(code="SOURCE_UNAVAILABLE", severity="critical", message=str(e))]
                self._ev(wf, "SOURCE_UNAVAILABLE", reason=str(e))
                self._ev(wf, "SUPERVISOR_NOTIFIED", message=f"Research provider unavailable: {e}")
                self.db.save(wf)
                return {"wf": wf}
            self._advance(wf)
        elif wf.route in ("work_done", "review_done", "after_final"):
            self._decide(wf)
        self.db.save(wf)
        return {"wf": wf}

    def _decide(self, wf: WorkflowState) -> None:
        if wf.current_stage is None:  # came back from final review
            return
        st = wf.stages[wf.current_stage]
        att = st.attempts[-1]
        used = len(st.attempts) - st.cycle_start
        if st.phase == "DONE":
            return
        if att.review is None and att.error is None and st.phase == "REVIEW":
            wf.route = "review"  # review not finished (reviewer crashed but retry budget remains)
            return
        if att.error and att.review is None:
            fb = [Issue(code="AGENT_ERROR", severity="critical", message=att.error)]
            if used <= st.max_retries:
                st.pending_feedback, st.phase, wf.route = fb, "WORK", "work"
                self._ev(wf, "RETRY_SCHEDULED", st.name, reason="agent_error", attempt=used + 1)
            else:
                self._halt(wf, st.name, "FAILED", f"Working agent failed {used} time(s): {att.error}", fb)
            return
        res = att.review
        if res.decision == Decision.APPROVED:
            st.status, st.phase, st.approved_output, st.pending_feedback = "APPROVED", "DONE", att.output, []
            self._ev(wf, "STAGE_APPROVED", st.name, attempts=used)
            self._advance(wf)
        elif used <= st.max_retries:
            st.pending_feedback, st.phase, wf.route = res.issues, "WORK", "work"
            self._ev(wf, "REWORK_REQUESTED", st.name, decision=res.decision.value, attempt_failed=used, next_attempt=used + 1,
                     feedback=[i.model_dump() for i in res.issues])
        else:
            self._halt(wf, st.name, "NEEDS_HUMAN_REVIEW", f"Retry limit ({st.max_retries}) exhausted; last decision {res.decision.value}.", res.issues)

    def n_work(self, state: GraphState) -> GraphState:
        wf = state["wf"]
        st = wf.stages[wf.current_stage]  # type: ignore[index]
        agent = self.working[st.name]
        att = Attempt(n=len(st.attempts) + 1, started_at=_utcnow())
        self._ev(wf, "WORK_STARTED", st.name, agent.name, attempt=att.n, feedback_items=len(st.pending_feedback))
        t0 = time.perf_counter()
        try:
            out = agent.run(self._ctx(wf), st.pending_feedback)
            att.output = out.model_dump(mode="json") if isinstance(out, BaseModel) else dict(out)
        except Exception as e:  # noqa: BLE001 - any agent failure must be captured, not crash the run
            att.error = f"{type(e).__name__}: {e}"
        att.work_seconds = round(time.perf_counter() - t0, 4)
        st.attempts.append(att)
        st.phase = "REVIEW"
        self._ev(wf, "WORK_FINISHED", st.name, agent.name, attempt=att.n, error=att.error, seconds=att.work_seconds)
        wf.route = "work_done"
        self.db.save(wf)
        return {"wf": wf}

    def n_review(self, state: GraphState) -> GraphState:
        wf = state["wf"]
        st = wf.stages[wf.current_stage]  # type: ignore[index]
        att = st.attempts[-1]
        rv = self.reviewers[st.name]
        t0 = time.perf_counter()
        try:
            att.review = rv.review(self._ctx(wf), att.output or {})
            st.review_error_count = 0
            att.review_seconds = round(time.perf_counter() - t0, 4)
            self._ev(wf, "REVIEW_DECISION", st.name, rv.name, attempt=att.n, decision=att.review.decision.value,
                     issues=[f"{i.severity}:{i.code}" for i in att.review.issues], seconds=att.review_seconds)
            wf.route = "review_done"
        except Exception as e:  # noqa: BLE001 - reviewer crashed: never treat as approval
            st.review_error_count += 1
            att.review_errors.append(f"{type(e).__name__}: {e}")
            self._ev(wf, "REVIEW_ERROR", st.name, rv.name, attempt=att.n, error=att.review_errors[-1], count=st.review_error_count)
            if st.review_error_count > self.settings.review_error_retries:
                self._halt(wf, st.name, "NEEDS_HUMAN_REVIEW", f"Review agent {rv.name} failed {st.review_error_count} times; output NOT accepted: {att.review_errors[-1]}",
                           [Issue(code="REVIEWER_ERROR", severity="critical", message=att.review_errors[-1])])
            else:
                wf.route = "review"  # retry the reviewer on the same output
        self.db.save(wf)
        return {"wf": wf}

    def n_final(self, state: GraphState) -> GraphState:
        wf = state["wf"]
        self._ev(wf, "FINAL_REVIEW_STARTED", agent=self.final.name)
        try:
            out = self.final.review_workflow(wf, self._ctx(wf))
        except Exception as e:  # noqa: BLE001
            wf.status, wf.route = "NEEDS_HUMAN_REVIEW", "end"
            wf.open_issues = [Issue(code="FINAL_REVIEW_ERROR", severity="critical", message=f"{type(e).__name__}: {e}")]
            self._ev(wf, "FINAL_REVIEW_ERROR", agent=self.final.name, error=str(e))
            self.db.save(wf)
            return {"wf": wf}
        wf.final_review = out.model_dump(mode="json")
        wf.final_review_attempts.append(wf.final_review)
        self._ev(wf, "FINAL_REVIEW_DECISION", agent=self.final.name, ready=out.ready_for_bda,
                 blocking=[i.code for i in out.blocking_issues], warnings=[i.code for i in out.warnings])
        if out.ready_for_bda:
            wf.status, wf.route, wf.open_issues = "AWAITING_BDA", "end", list(out.warnings)
            self._ev(wf, "AWAITING_BDA_APPROVAL")
        else:
            target = next((i.code.split(":", 1)[1] for i in out.blocking_issues if i.code.startswith("REWORK:")), None)
            if target and wf.final_review_rework_used < self.settings.max_final_review_reworks:
                wf.final_review_rework_used += 1
                self._reset_from(wf, target, out.blocking_issues)
                self._ev(wf, "FINAL_REVIEW_REWORK", target, blocking=[i.message for i in out.blocking_issues])
            else:
                wf.status, wf.route, wf.open_issues = "NEEDS_HUMAN_REVIEW", "end", out.blocking_issues
                self._ev(wf, "APPROVAL_BLOCKED", blocking=[i.message for i in out.blocking_issues])
                self._ev(wf, "SUPERVISOR_NOTIFIED", message="Final Action Review blocked approval; unresolved issues are available to the BDA.")
        self.db.save(wf)
        return {"wf": wf}

    def _reset_from(self, wf: WorkflowState, stage: str, feedback: list[Issue]) -> None:
        idx = STAGES.index(stage)
        for s in STAGES[idx:]:
            st = wf.stages[s]
            st.status, st.phase, st.approved_output, st.failure_reason, st.review_error_count = "PENDING", "WORK", None, None, 0
            st.cycle_start = len(st.attempts)  # earlier versions stay in st.attempts
            st.pending_feedback = feedback if s == stage else []
        wf.current_stage, wf.route, wf.status = stage, "work", "RUNNING"
        wf.stages[stage].status = "IN_PROGRESS"

    # ---------------- graph wiring ----------------
    def _build(self):
        g = StateGraph(GraphState)
        g.add_node("supervisor", self.n_supervisor)
        g.add_node("work", self.n_work)
        g.add_node("review", self.n_review)
        g.add_node("final_review", self.n_final)
        g.add_edge(START, "supervisor")
        g.add_conditional_edges("supervisor", lambda s: {"work": "work", "review": "review", "final_review": "final_review"}.get(s["wf"].route, "end"),
                                {"work": "work", "review": "review", "final_review": "final_review", "end": END})
        g.add_edge("work", "supervisor")
        g.add_edge("review", "supervisor")
        g.add_edge("final_review", "supervisor")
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
        # Keep stored icp_profile compact and canonical; keep empty dict on Sarvam default so legacy tests match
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

    def submit_bda_decision(self, run_id: str, decision: BDADecision) -> WorkflowState:
        wf = self.db.load(run_id)
        if wf is None:
            raise KeyError(run_id)
        if wf.status != "AWAITING_BDA":
            raise ValueError(f"Run is {wf.status}; a BDA decision is only accepted while AWAITING_BDA.")
        wf.bda_decisions.append(decision)
        self._ev(wf, "BDA_DECISION", decision=decision.decision, actor=decision.actor, comments=decision.comments, next_steps=decision.next_step_decisions)
        if decision.decision == "APPROVE":
            wf.status, wf.route = "APPROVED_BY_BDA", "end"
        elif decision.decision == "REJECT":
            wf.status, wf.route = "REJECTED_BY_BDA", "end"
        else:
            if wf.bda_cycles >= self.settings.max_bda_cycles:
                wf.status = "NEEDS_HUMAN_REVIEW"
                wf.open_issues = [Issue(code="BDA_CYCLE_LIMIT", severity="major", message="Maximum BDA modification cycles reached.")]
                self.db.save(wf)
                self._sync_company_link(wf)
                return wf
            wf.bda_cycles += 1
            self._reset_from(wf, decision.rework_stage or "reporting", [Issue(code="BDA_FEEDBACK", severity="major", message=decision.comments or "BDA requested modifications.")])
            self.db.save(wf)
            return self._run_graph(wf)
        self.db.save(wf)
        self._sync_company_link(wf)
        return wf
