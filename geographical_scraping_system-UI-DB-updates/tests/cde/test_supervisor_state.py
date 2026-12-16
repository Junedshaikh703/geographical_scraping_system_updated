"""Supervisor decisions, retry counters, versions, error handling, persistence, structured logs."""
import json
from pathlib import Path

from app.cde.agents.base import WorkingAgent
from app.cde.agents.discovery import DiscoveryAgent
from app.cde.schemas import STAGES, Decision, WorkflowState
from app.cde.store import Store


class RaisingAgent(WorkingAgent):
    """MOCK: working agent that always raises."""
    name, stage = "mock_raiser", "discovery"
    def run(self, ctx, feedback):
        raise ConnectionError("upstream 503")


class MalformedAgent(WorkingAgent):
    """MOCK: returns a dict missing required fields."""
    name, stage = "mock_malformed", "discovery"
    def run(self, ctx, feedback):
        return {"company_name": "Sarvam AI"}


class FailOnceAgent(WorkingAgent):
    """MOCK: raises on first call, then behaves."""
    name, stage = "mock_failonce", "discovery"
    n = 0
    def run(self, ctx, feedback):
        FailOnceAgent.n += 1
        if FailOnceAgent.n == 1:
            raise TimeoutError("flaky")
        return DiscoveryAgent().run(ctx, feedback)


def test_agent_exception_retried_then_marked_failed(make_engine):
    eng = make_engine(working={"discovery": RaisingAgent()}); wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="e1")
    st = wf.stages["discovery"]
    assert st.status == "FAILED" and wf.status == "FAILED"
    assert len(st.attempts) == 3 and all("ConnectionError" in a.error for a in st.attempts)
    assert "failed 3 time" in st.failure_reason


def test_agent_exception_then_recovery(make_engine):
    FailOnceAgent.n = 0
    eng = make_engine(working={"discovery": FailOnceAgent()}); wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="e2")
    st = wf.stages["discovery"]
    assert wf.status == "AWAITING_BDA" and len(st.attempts) == 2 and st.attempts[0].error and st.attempts[1].review.decision == Decision.APPROVED


def test_malformed_output_rejected_by_reviewer_and_halts(make_engine):
    eng = make_engine(working={"discovery": MalformedAgent()}); wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="e3")
    st = wf.stages["discovery"]
    assert st.status == "NEEDS_HUMAN_REVIEW" and all(a.review.decision == Decision.REJECTED for a in st.attempts)
    assert any(i.code == "SCHEMA_INVALID" for i in wf.open_issues)


def test_retry_counters_and_failure_reasons_recorded(make_engine, settings):
    s = settings.model_copy(update={"max_retries": {"discovery": 1}})
    eng = make_engine(settings=s, working={"discovery": MalformedAgent()}); wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="e4")
    st = wf.stages["discovery"]
    assert st.max_retries == 1 and len(st.attempts) == 2 and st.failure_reason
    assert wf.stages["research"].max_retries == 2  # other stages keep default


def test_state_persisted_and_reloadable(make_engine):
    eng = make_engine(); wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="p1")
    loaded = eng.db.load("p1")
    assert loaded is not None and loaded.model_dump() == wf.model_dump()
    # a brand-new Store object on the same database sees the same run (survives process restart)
    again = Store(eng.settings.database_url, eng.settings.runs_dir).load("p1")
    assert again.status == "AWAITING_BDA" and again.stages["reporting"].approved_output == wf.stages["reporting"].approved_output
    assert eng.db.load("missing") is None


def test_trace_is_complete_ordered_and_structured(make_engine, settings):
    eng = make_engine(); wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="tr1")
    ev = eng.db.events("tr1")
    kinds = [e["type"] for e in ev]
    assert kinds[0] == "RUN_STARTED" and kinds[-1] == "AWAITING_BDA_APPROVAL"
    for s in STAGES:
        assert any(e["type"] == "WORK_FINISHED" and e["stage"] == s for e in ev)
        assert any(e["type"] == "REVIEW_DECISION" and e["stage"] == s for e in ev)
        assert any(e["type"] == "STAGE_APPROVED" and e["stage"] == s for e in ev)
    assert kinds.index("FINAL_REVIEW_DECISION") > max(i for i, e in enumerate(ev) if e["type"] == "STAGE_APPROVED")
    lines = (Path(settings.runs_dir) / "tr1" / "trace.jsonl").read_text().splitlines()
    assert len(lines) == len(ev) and all(json.loads(l)["run_id"] == "tr1" for l in lines)


def test_workflow_order_is_sequential(make_engine):
    eng = make_engine(); eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="ord")
    approved = [e["stage"] for e in eng.db.events("ord") if e["type"] == "STAGE_APPROVED"]
    assert approved == STAGES


def test_working_and_review_agents_are_distinct_objects(make_engine):
    eng = make_engine()
    for s in STAGES:
        assert eng.working[s] is not eng.reviewers[s] and eng.working[s].name != eng.reviewers[s].name
    assert len({type(a) for a in eng.reviewers.values()}) == 6
