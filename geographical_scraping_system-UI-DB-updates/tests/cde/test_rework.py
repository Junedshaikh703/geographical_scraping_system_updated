"""C. Rework scenarios 1-7 through the real Supervisor graph. Stub agents are MOCK and labelled as such."""
import copy

import pytest

from app.cde.agents.base import ReviewAgent, WorkingAgent
from app.cde.agents.discovery import DiscoveryAgent
from app.cde.agents.reporting import ReportingAgent
from app.cde.agents.research import ResearchAgent
from app.cde.agents.verification import VerificationAgent
from app.cde.evidence import EvidenceStore
from app.cde.schemas import STAGES, Decision, ReviewResult
from app.cde.research_providers import LocalCorpusProvider  # noqa: F401


def run(eng, rid="t1"):
    return eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id=rid)


def events(eng, wf, type_=None):
    ev = eng.db.events(wf.run_id)
    return [e for e in ev if e["type"] == type_] if type_ else ev


# ---- Scenario 1: approved on first attempt ----
def test_s1_first_attempt_approval(make_engine):
    eng = make_engine(); wf = run(eng)
    assert wf.status == "AWAITING_BDA"
    assert all(wf.stages[s].status == "APPROVED" and len(wf.stages[s].attempts) == 1 for s in STAGES)
    assert not events(eng, wf, "REWORK_REQUESTED")
    assert wf.final_review["ready_for_bda"]


# ---- Scenario 2: rejected, corrected, approved on 2nd attempt (REAL agent, degraded on first attempt) ----
class DegradedFirstResearch(ResearchAgent):
    """MOCK fault injection: first attempt only sees source S1, then behaves normally once the reviewer's feedback arrives."""
    def run(self, ctx, feedback):
        if not feedback:
            from app.cde.agents.base import AgentContext
            small = AgentContext(ctx.company, ctx.website, ctx.store.restricted({"S1"}), ctx.settings, ctx.llm, ctx.prior)
            return super().run(small, feedback)
        return super().run(ctx, feedback)


def test_s2_rejected_then_corrected_and_approved_second_attempt(make_engine):
    eng = make_engine(working={"research": DegradedFirstResearch()}); wf = run(eng)
    st = wf.stages["research"]
    assert wf.status == "AWAITING_BDA" and st.status == "APPROVED"
    assert len(st.attempts) == 2
    first, second = st.attempts
    assert first.review.decision == Decision.NEEDS_REVISION and "INSUFFICIENT_SOURCES" in {i.code for i in first.review.issues}
    assert second.review.decision == Decision.APPROVED
    assert first.output is not None and first.output != second.output  # previous version preserved
    assert st.approved_output == second.output
    rw = events(eng, wf, "REWORK_REQUESTED")
    assert len(rw) == 1 and rw[0]["stage"] == "research" and rw[0]["feedback"]
    assert wf.stages["discovery"].attempts and len(wf.stages["discovery"].attempts) == 1  # other stages untouched


# ---- Scenario 3: repeated failure -> retry limit ----
class AlwaysBadDiscovery(WorkingAgent):
    """MOCK: always returns a claim with a fabricated quote."""
    name, stage = "mock_bad_discovery", "discovery"
    calls = 0
    def run(self, ctx, feedback):
        AlwaysBadDiscovery.calls += 1
        out = DiscoveryAgent().run(ctx, [])
        out.claims[0].evidence[0].quote = "Sarvam has 9,000 employees across 40 countries."
        return out


@pytest.mark.parametrize("retries", [0, 1, 3])
def test_s3_retry_limit_exhausted_marks_needs_human_review(make_engine, settings, retries):
    AlwaysBadDiscovery.calls = 0
    s = settings.model_copy(update={"max_retries": {"discovery": retries}})
    eng = make_engine(settings=s, working={"discovery": AlwaysBadDiscovery()}); wf = run(eng, f"t3-{retries}")
    st = wf.stages["discovery"]
    assert AlwaysBadDiscovery.calls == retries + 1                      # configurable per agent, no infinite loop
    assert len(st.attempts) == retries + 1
    assert st.status == "NEEDS_HUMAN_REVIEW" and "Retry limit" in st.failure_reason
    assert wf.status == "NEEDS_HUMAN_REVIEW" and wf.final_review is None  # never reaches final review / BDA
    assert st.approved_output is None                                     # not silently accepted
    assert all(wf.stages[x].status == "PENDING" for x in STAGES[1:])
    assert any(i.code == "UNSUPPORTED_QUOTE" for i in wf.open_issues)     # BDA can inspect unresolved issues
    assert events(eng, wf, "SUPERVISOR_NOTIFIED")
    assert all(a.output is not None for a in st.attempts)                 # every version kept


# ---- Scenario 4: the Review Agent itself errors ----
class CrashingReviewer(ReviewAgent):
    """MOCK: reviewer that raises."""
    name, stage = "mock_crashing_reviewer", "research"
    calls = 0
    def check(self, ctx, out):  # never reached
        raise AssertionError
    def review(self, ctx, raw):
        CrashingReviewer.calls += 1
        raise RuntimeError("reviewer backend exploded")


class FlakyReviewer(ReviewAgent):
    """MOCK: crashes once, then delegates to the real reviewer."""
    name, stage = "mock_flaky_reviewer", "research"
    n = 0
    def check(self, ctx, out):
        raise AssertionError
    def review(self, ctx, raw):
        from app.cde.agents.research import ResearchReviewAgent
        FlakyReviewer.n += 1
        if FlakyReviewer.n == 1:
            raise TimeoutError("transient")
        return ResearchReviewAgent().review(ctx, raw)


def test_s4_reviewer_always_errors_output_not_accepted(make_engine):
    CrashingReviewer.calls = 0
    eng = make_engine(reviewers={"research": CrashingReviewer()}); wf = run(eng)
    st = wf.stages["research"]
    assert CrashingReviewer.calls == eng.settings.review_error_retries + 1
    assert st.status == "NEEDS_HUMAN_REVIEW" and st.approved_output is None
    assert "output NOT accepted" in st.failure_reason and wf.status == "NEEDS_HUMAN_REVIEW"
    assert len(events(eng, wf, "REVIEW_ERROR")) == CrashingReviewer.calls
    assert wf.stages["decision_makers"].status == "PENDING"


def test_s4_transient_reviewer_error_is_retried_then_proceeds(make_engine):
    FlakyReviewer.n = 0
    eng = make_engine(reviewers={"research": FlakyReviewer()}); wf = run(eng)
    assert wf.status == "AWAITING_BDA" and len(wf.stages["research"].attempts) == 1  # same output re-reviewed, not regenerated
    assert wf.stages["research"].attempts[0].review_errors


# ---- Scenario 5: critical source unavailable ----
def test_s5a_provider_cannot_load_sources_run_fails_gracefully(settings):
    from app.cde.store import Store
    from app.cde.supervisor import Engine
    s = settings.model_copy(update={"corpus_dir": "/nonexistent/path"})
    eng = Engine(s, Store(s.database_url, s.runs_dir)); wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="t5a")
    assert wf.status == "FAILED" and wf.open_issues[0].code == "SOURCE_UNAVAILABLE"
    assert all(st.attempts == [] for st in wf.stages.values())
    assert [e for e in eng.db.events("t5a") if e["type"] == "SUPERVISOR_NOTIFIED"]


def test_s5b_official_site_missing_discovery_cannot_pass(make_engine, real_store):
    no_official = real_store.restricted({"S5", "S6", "S7", "S8", "S9"})
    eng = make_engine(evidence=no_official); wf = run(eng, "t5b")
    st = wf.stages["discovery"]
    assert st.status == "NEEDS_HUMAN_REVIEW" and wf.status == "NEEDS_HUMAN_REVIEW"
    assert len(st.attempts) == 3 and any(i.code == "NO_OFFICIAL_SOURCE" for i in wf.open_issues)


def test_s5c_missing_credentials_handled(settings):
    from app.cde.evidence import SourceUnavailable
    from app.cde.research_providers import TavilyProvider, get_research_provider
    with pytest.raises(SourceUnavailable):
        TavilyProvider(None)
    with pytest.raises(SourceUnavailable):
        get_research_provider(settings.model_copy(update={"research_provider": "tavily", "tavily_api_key": None}))


# ---- Scenario 6: two credible sources contradict ----
def test_s6_contradiction_surfaced_not_silently_resolved(make_engine):
    eng = make_engine(); wf = run(eng, "t6")
    ver = wf.stages["verification"].approved_output
    ceo = next(c for c in ver["conflicts"] if c["attribute"] == "CEO identity")
    assert {v["source_id"] for v in ceo["values"]} == {"S1", "S8"} and ceo["resolution"] == "UNRESOLVED"
    md = wf.stages["reporting"].approved_output["markdown"]
    assert "CEO identity" in md and "TITLE CONFLICT" in md
    assert wf.status == "AWAITING_BDA" and any(w["code"] == "OPEN_CONFLICTS" for w in wf.final_review["warnings"])


class ConflictHidingVerification(VerificationAgent):
    """MOCK: verification agent that drops every conflict."""
    def run(self, ctx, feedback):
        out = super().run(ctx, feedback); out.conflicts = []; out.affected_claim_ids = []
        return out


def test_s6_agent_that_hides_conflict_is_blocked(make_engine):
    eng = make_engine(working={"verification": ConflictHidingVerification()}); wf = run(eng, "t6b")
    st = wf.stages["verification"]
    assert st.status == "NEEDS_HUMAN_REVIEW" and any(i.code == "CONFLICT_OMITTED" for i in wf.open_issues)


# ---- Scenario 7: unsupported conclusion in the final report ----
class OverclaimingThenFixedReport(ReportingAgent):
    """MOCK: first attempt adds an unsupported conclusion; second attempt (after feedback) is the real report."""
    def run(self, ctx, feedback):
        out = super().run(ctx, feedback)
        if not feedback:
            out.conclusions.append(type(out.conclusions[0])(text="Sarvam will definitely buy from HypotheticalCo.", basis_claim_ids=[]))
        return out


class AlwaysOverclaimingReport(ReportingAgent):
    """MOCK: never fixes the unsupported conclusion."""
    def run(self, ctx, feedback):
        out = super().run(ctx, feedback)
        out.conclusions.append(type(out.conclusions[0])(text="Sarvam will definitely buy from HypotheticalCo.", basis_claim_ids=[]))
        return out


def test_s7_unsupported_conclusion_rejected_then_reworked(make_engine):
    eng = make_engine(working={"reporting": OverclaimingThenFixedReport()}); wf = run(eng, "t7")
    st = wf.stages["reporting"]
    assert len(st.attempts) == 2 and st.attempts[0].review.decision == Decision.REJECTED
    assert "UNSUPPORTED_CONCLUSION" in {i.code for i in st.attempts[0].review.issues}
    assert wf.status == "AWAITING_BDA" and not any("definitely" in c["text"] for c in st.approved_output["conclusions"])


def test_s7_persistent_unsupported_conclusion_never_reaches_bda(make_engine):
    eng = make_engine(working={"reporting": AlwaysOverclaimingReport()}); wf = run(eng, "t7b")
    assert wf.status == "NEEDS_HUMAN_REVIEW" and wf.stages["reporting"].status == "NEEDS_HUMAN_REVIEW"
    assert wf.final_review is None and wf.stages["reporting"].approved_output is None


class LenientReportReviewer(ReviewAgent):
    """MOCK: a broken reviewer that approves everything."""
    name, stage = "mock_rubber_stamp", "reporting"
    def check(self, ctx, out):
        return [], ["rubber_stamp"]


class ConflictDroppingReport(ReportingAgent):
    """MOCK: report that omits the source-conflict wording."""
    def run(self, ctx, feedback):
        out = super().run(ctx, feedback)
        out.markdown = out.markdown.replace("CEO identity", "leadership")
        return out


def test_s7_final_action_review_blocks_when_stage_reviewer_fails_to_catch(make_engine):
    """Defence in depth: even with a rubber-stamp stage reviewer, the Final Action Review blocks the report."""
    eng = make_engine(working={"reporting": ConflictDroppingReport()}, reviewers={"reporting": LenientReportReviewer()}); wf = run(eng, "t7c")
    assert wf.status == "NEEDS_HUMAN_REVIEW" and wf.final_review["ready_for_bda"] is False
    assert any("CEO identity" in i["message"] for i in wf.final_review["blocking_issues"])
    assert wf.final_review_rework_used == 1                                  # one bounded rework attempted
    assert events(eng, wf, "APPROVAL_BLOCKED")
