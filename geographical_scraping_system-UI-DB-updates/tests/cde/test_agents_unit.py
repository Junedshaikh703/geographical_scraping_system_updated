"""Unit tests for all 6 working agents on the REAL Sarvam corpus (no mocks)."""
import re
from pathlib import Path

import pytest

from app.cde.agents.decision_makers import DecisionMakerAgent
from app.cde.agents.discovery import DiscoveryAgent
from app.cde.agents.qualification import QualificationAgent
from app.cde.agents.reporting import ReportingAgent
from app.cde.agents.research import ResearchAgent
from app.cde.agents.verification import VerificationAgent
from app.cde.checks import detect_funding_staleness, detect_role_conflicts
from app.cde.schemas import STAGE_SCHEMAS

AGENTS = [
    ("discovery", DiscoveryAgent),
    ("research", ResearchAgent),
    ("decision_makers", DecisionMakerAgent),
    ("qualification", QualificationAgent),
    ("verification", VerificationAgent),
    ("reporting", ReportingAgent),
]


@pytest.mark.parametrize("stage,W", AGENTS)
def test_working_agent_output_validates(stage, W, ctx_for):
    ctx = ctx_for(stage)
    w = W()
    assert w.stage == stage
    out = w.run(ctx, [])
    raw = out.model_dump(mode="json")
    STAGE_SCHEMAS[stage].model_validate(raw)


def test_discovery_identifies_company_and_labels_opportunities_as_inference(ctx_for):
    out = DiscoveryAgent().run(ctx_for("discovery"), [])
    assert out.company_name == "Sarvam AI" and "sarvam.ai" in out.official_website
    assert len(out.products) >= 2 and out.opportunities
    assert all(o.counter_considerations for o in out.opportunities)
    assert set(out.sources_used) <= {"S1", "S2", "S3", "S4"}  # discovery is official-source only


def test_research_flags_real_contradiction_and_staleness(ctx_for):
    out = ResearchAgent().run(ctx_for("research"), [])
    assert any("CEO identity" in f for f in out.flags)
    assert any("total funding raised" in f for f in out.flags)
    assert len(out.topics_covered) >= 12


def test_decision_makers_only_real_sarvam_people_no_contacts(ctx_for):
    out = DecisionMakerAgent().run(ctx_for("decision_makers"), [])
    names = {p.name for p in out.people}
    assert {"Vivek Raghavan", "Pratyush Kumar", "Sashikumar Sreedharan"} <= names
    assert all(p.contact.email is None and p.contact.phone is None for p in out.people)
    assert all(p.evidence for p in out.people)
    assert {p.name for p in out.people if p.title_conflict} == {"Vivek Raghavan", "Pratyush Kumar"}


def test_qualification_score_arithmetic_and_tier(ctx_for):
    out = QualificationAgent().run(ctx_for("qualification"), [])
    assert out.total_score == round(sum(c.weight * c.score / 5 for c in out.criteria), 2)
    assert sum(c.weight for c in out.criteria) == 100
    uc = next(c for c in out.criteria if c.name == "use_case_fit")
    assert uc.score <= 3 and "capped" in uc.rationale  # no explicit vendor demand in sources
    assert "hypothetical" in out.demand_vs_capability_note.lower()


def test_verification_reports_conflicts_unresolved(ctx_for):
    out = VerificationAgent().run(ctx_for("verification"), [])
    assert {c.attribute for c in out.conflicts} == {"CEO identity", "total funding raised"}
    assert all(c.resolution == "UNRESOLVED" for c in out.conflicts)
    assert out.critical_checks["Series B first close of $234M"] == "CONFIRMED"
    assert out.critical_checks["Sashikumar Sreedharan is President & CBO"] == "SINGLE_SOURCE_PRESS"


def test_regression_funding_conflict_uses_amount_raised_not_planned_round(real_store):
    """Regression: first run reported '$300M' (planned size) instead of $234M raised."""
    c = detect_funding_staleness(real_store)[0]
    assert c.values[1].value.startswith("$234M")
    assert c.values[0].value == "$41M"


def test_regression_newer_fact_not_downgraded(ctx_for):
    out = VerificationAgent().run(ctx_for("verification"), [])
    series_b = next(i for i in out.items if i.claim_id == "C-S5-06-funding")
    assert series_b.status == "CONFIRMED"
    old = next(i for i in out.items if i.claim_id == "C-S1-02-funding")
    assert old.status == "POSSIBLY_OUTDATED"


def test_regression_topic_regex_word_boundary(real_store):
    from app.cde.agents.extract import build_pool
    pool = build_pool(real_store)
    assert not any(c.topic == "funding" and "Evaluations" in c.text for c in pool)


def test_report_has_all_sections_and_next_steps(ctx_for):
    out = ReportingAgent().run(ctx_for("reporting"), [])
    assert all(f"## {s}" in out.markdown for s in out.sections)
    assert out.next_steps
    assert "BDA" not in out.markdown
    assert "@" not in out.markdown


def test_role_conflict_detector_negative_case(real_store):
    """No conflict when only one source asserts a CEO."""
    only = real_store.restricted({"S1", "S2"})
    assert detect_role_conflicts(only) == []


def test_no_outreach_code_exists_in_package():
    src = "\n".join(p.read_text() for p in (Path(__file__).resolve().parents[2] / "app" / "cde").glob("**/*.py"))
    assert not re.search(r"smtplib|sendmail|sendgrid|mailgun|twilio|\.send_message|linkedin\.com/messaging", src, re.I)
