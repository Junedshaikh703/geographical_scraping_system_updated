"""B. Review Agent tests. Each case takes a genuine approved output and corrupts it (MOCK mutation), then asserts the
dedicated reviewer catches the problem with the right issue code and refuses to approve."""
import copy

import pytest

from app.cde.agents.decision_makers import DecisionMakerReviewAgent
from app.cde.agents.discovery import DiscoveryReviewAgent
from app.cde.agents.qualification import QualificationReviewAgent
from app.cde.agents.reporting import ReportingReviewAgent
from app.cde.agents.research import ResearchReviewAgent
from app.cde.agents.verification import VerificationReviewAgent
from app.cde.evidence import EvidenceDoc, EvidenceStore
from app.cde.schemas import Decision


def codes(res):
    return {i.code for i in res.issues}


def review(R, ctx, raw):
    return R().review(ctx, raw)


# ---------- malformed structured output (all reviewers) ----------
@pytest.mark.parametrize("stage,R", [("discovery", DiscoveryReviewAgent), ("research", ResearchReviewAgent), ("decision_makers", DecisionMakerReviewAgent),
                                      ("qualification", QualificationReviewAgent), ("verification", VerificationReviewAgent), ("reporting", ReportingReviewAgent)])
def test_malformed_output_rejected(stage, R, ctx_for):
    res = review(R, ctx_for(stage), {"garbage": True})
    assert res.decision == Decision.REJECTED and "SCHEMA_INVALID" in codes(res)


# ---------- discovery ----------
def test_discovery_incomplete_information(ctx_for, prior):
    raw = prior["discovery"]; raw["products"] = ["Arya"]; raw["industry"] = "UNKNOWN"; raw["opportunities"] = []
    res = review(DiscoveryReviewAgent, ctx_for("discovery"), raw)
    assert res.decision == Decision.NEEDS_REVISION
    assert {"INSUFFICIENT_PRODUCTS", "INSUFFICIENT_PROFILE", "NO_OPPORTUNITY_HYPOTHESES"} <= codes(res)


def test_discovery_wrong_company_and_website(ctx_for, prior):
    raw = prior["discovery"]; raw["company_name"] = "Krutrim"; raw["official_website"] = "https://www.olakrutrim.com"
    res = review(DiscoveryReviewAgent, ctx_for("discovery"), raw)
    assert res.decision == Decision.REJECTED and {"WRONG_COMPANY", "WRONG_WEBSITE"} <= codes(res)


def test_discovery_unsupported_and_incorrect_claims(ctx_for, prior):
    raw = prior["discovery"]
    bad = copy.deepcopy(raw["claims"][0]); bad["id"] = "C-BAD-1"; bad["evidence"][0]["quote"] = "Sarvam was founded in 2019 in Mumbai by Elon Musk."
    wrong_year = copy.deepcopy(raw["claims"][1]); wrong_year["id"] = "C-BAD-2"
    wrong_year["text"] = "Sarvam was founded in August 2019 by Dr. Vivek Raghavan."   # real quote, false claim text
    nosrc = copy.deepcopy(raw["claims"][2]); nosrc["id"] = "C-BAD-3"; nosrc["evidence"] = []
    raw["claims"] += [bad, wrong_year, nosrc]; raw["products"].append("Quantum Teleporter")
    res = review(DiscoveryReviewAgent, ctx_for("discovery"), raw)
    assert res.decision == Decision.REJECTED
    assert {"UNSUPPORTED_QUOTE", "CLAIM_NOT_ENTAILED", "UNSUPPORTED_CLAIM", "UNSUPPORTED_PRODUCT"} <= codes(res)


def test_discovery_insufficient_sources_no_official(ctx_for, prior, real_store):
    press_only = real_store.restricted({"S5", "S6"})
    res = review(DiscoveryReviewAgent, ctx_for("discovery", press_only), prior["discovery"])
    assert res.decision == Decision.REJECTED and "NO_OFFICIAL_SOURCE" in codes(res)


# ---------- research ----------
def test_research_insufficient_sources(ctx_for, prior):
    raw = prior["research"]
    raw["claims"] = [c for c in raw["claims"] if c["evidence"][0]["source_id"] == "S1"]
    res = review(ResearchReviewAgent, ctx_for("research"), raw)
    assert res.decision == Decision.NEEDS_REVISION
    assert "INSUFFICIENT_SOURCES" in codes(res) and any(c.startswith("MISSING_TOPIC:") for c in codes(res))


def test_research_unflagged_contradiction(ctx_for, prior):
    raw = prior["research"]; raw["flags"] = []
    res = review(ResearchReviewAgent, ctx_for("research"), raw)
    assert "UNFLAGGED_CONTRADICTION" in codes(res)


def test_research_assumption_presented_as_fact(ctx_for, prior):
    raw = prior["research"]; raw["opportunities"][0]["rationale"] = "Sarvam will definitely buy infrastructure from us."
    res = review(ResearchReviewAgent, ctx_for("research"), raw)
    assert res.decision == Decision.REJECTED and "ASSUMPTION_PRESENTED_AS_FACT" in codes(res)


def test_research_fabricated_quote(ctx_for, prior):
    raw = prior["research"]; raw["claims"][0]["evidence"][0]["quote"] = "Sarvam has 5,000 employees and $2B in revenue."
    res = review(ResearchReviewAgent, ctx_for("research"), raw)
    assert res.decision == Decision.REJECTED and "UNSUPPORTED_QUOTE" in codes(res)


# ---------- decision makers ----------
def test_decision_maker_fabricated_person_and_email(ctx_for, prior):
    raw = prior["decision_makers"]
    fake = copy.deepcopy(raw["people"][0]); fake["name"] = "Rohan Mehta"; fake["title"] = "CIO"
    fake["contact"] = {"email": "rohan.mehta@sarvam.ai", "phone": None, "evidence_quote": None}
    raw["people"].append(fake)
    res = review(DecisionMakerReviewAgent, ctx_for("decision_makers"), raw)
    assert res.decision == Decision.REJECTED
    assert {"NAME_NOT_IN_EVIDENCE", "UNVERIFIED_CONTACT"} <= codes(res)


def test_decision_maker_customer_executive_is_not_sarvam_employee(ctx_for, prior, real_store):
    """MOCK corpus addition: a customer-side exec quoted next to Sarvam."""
    line = "Tata Capital Chief Digital Officer Shallu Kaushik commented on the partnership with Sarvam."
    extra = EvidenceDoc(source_id="SX", url="https://example.test/x", title="mock", publisher="mock", source_type="PRESS", retrieved_at="2026-12-03T00:00:00Z",
                        retrieval_method="MOCK", text=line)
    store = EvidenceStore(list(real_store.docs.values()) + [extra])
    raw = prior["decision_makers"]
    p = copy.deepcopy(raw["people"][0]); p.update(name="Shallu Kaushik", title="Chief Digital Officer", relevance="HIGH")
    p["evidence"] = [{"source_id": "SX", "url": "https://example.test/x", "quote": line}]
    raw["people"].append(p)
    res = review(DecisionMakerReviewAgent, ctx_for("decision_makers", store), raw)
    assert res.decision == Decision.REJECTED and {"AFFILIATION_UNVERIFIED", "WRONG_ORGANISATION"} <= codes(res)


def test_decision_maker_relevance_and_unflagged_title_conflict(ctx_for, prior):
    raw = prior["decision_makers"]
    chap = next(p for p in raw["people"] if p["name"] == "Devendra Chaplot"); chap["relevance"] = "HIGH"
    for p in raw["people"]:
        p["title_conflict"] = False
    res = review(DecisionMakerReviewAgent, ctx_for("decision_makers"), raw)
    assert {"RELEVANCE_MISMATCH", "TITLE_CONFLICT_NOT_FLAGGED"} <= codes(res) and res.decision == Decision.NEEDS_REVISION


# ---------- qualification ----------
def test_qualification_arithmetic_tier_and_tampering(ctx_for, prior):
    raw = prior["qualification"]; raw["total_score"] = 92.0; raw["tier"] = "HIGH_PRIORITY"; raw["criteria"][0]["weight"] = 40
    res = review(QualificationReviewAgent, ctx_for("qualification"), raw)
    assert res.decision == Decision.REJECTED and {"ARITHMETIC_ERROR", "WEIGHT_TAMPERED"} <= codes(res)


def test_qualification_unsupported_high_score_and_conflated_demand(ctx_for, prior):
    raw = prior["qualification"]
    uc = next(c for c in raw["criteria"] if c["name"] == "use_case_fit"); uc["score"] = 5
    ind = next(c for c in raw["criteria"] if c["name"] == "industry_fit"); ind["basis_claim_ids"] = []; ind["score"] = 5
    raw["total_score"] = round(sum(c["weight"] * c["score"] / 5 for c in raw["criteria"]), 2)
    res = review(QualificationReviewAgent, ctx_for("qualification"), raw)
    assert {"DEMAND_NOT_EVIDENCED", "UNSUPPORTED_HIGH_SCORE"} <= codes(res) and res.decision == Decision.REJECTED


def test_qualification_unknown_basis_claim(ctx_for, prior):
    raw = prior["qualification"]; raw["criteria"][0]["basis_claim_ids"] = ["C-NOPE-99-x"]
    assert "UNKNOWN_BASIS_CLAIM" in codes(review(QualificationReviewAgent, ctx_for("qualification"), raw))


# ---------- verification ----------
def test_verification_omitted_conflict_and_overconfidence(ctx_for, prior):
    raw = prior["verification"]; raw["conflicts"] = [c for c in raw["conflicts"] if c["attribute"] != "CEO identity"]
    for i in raw["items"]:
        if i["claim_id"] in raw["affected_claim_ids"]:
            i["confidence"] = 0.95
    res = review(VerificationReviewAgent, ctx_for("verification"), raw)
    assert res.decision == Decision.REJECTED and {"CONFLICT_OMITTED", "OVERCONFIDENT_ON_CONFLICT"} <= codes(res)


def test_verification_confirmed_without_evidence(ctx_for, prior):
    raw = prior["verification"]
    one = next(i for i in raw["items"] if i["status"] == "SINGLE_SOURCE_OFFICIAL"); one["status"] = "CONFIRMED"
    res = review(VerificationReviewAgent, ctx_for("verification"), raw)
    assert "CONFIRMED_WITHOUT_EVIDENCE" in codes(res) and res.decision == Decision.REJECTED


def test_verification_silent_resolution_is_rejected_by_schema(ctx_for, prior):
    """The schema only allows resolution=UNRESOLVED, so marking a conflict resolved is a malformed output."""
    raw = prior["verification"]; raw["conflicts"][0]["resolution"] = "RESOLVED"
    res = review(VerificationReviewAgent, ctx_for("verification"), raw)
    assert res.decision == Decision.REJECTED and "SCHEMA_INVALID" in codes(res)


def test_verification_wrong_status_and_wrong_amount(ctx_for, prior):
    raw = prior["verification"]
    raw["critical_checks"]["Series B first close of $234M"] = "UNVERIFIED"
    fund = next(c for c in raw["conflicts"] if c["attribute"] == "total funding raised")
    fund["values"][1]["value"] = "$300M (Series B first close)"
    fund["values"][1]["quote"] = "Sarvam closed the first tranche of a $300 Mn Series B, raising $234 Mn at a $1.5 Bn valuation."
    res = review(VerificationReviewAgent, ctx_for("verification"), raw)
    assert {"STATUS_MISMATCH", "WRONG_AMOUNT_IN_CONFLICT"} <= codes(res)


def test_verification_inference_presented_as_verified(ctx_for, prior):
    raw = prior["verification"]
    opp = next(i for i in raw["items"] if i["claim_id"].startswith("OPP-")); opp["status"] = "CONFIRMED"; opp["corroborating_sources"] = ["S1", "S2"]
    assert "INFERENCE_NOT_LABELLED" in codes(review(VerificationReviewAgent, ctx_for("verification"), raw))


# ---------- reporting (scenario 7 at reviewer level) ----------
def test_report_unsupported_conclusions(ctx_for, prior):
    raw = prior["reporting"]
    raw["conclusions"].append({"text": "Sarvam will definitely sign a contract this quarter.", "basis_claim_ids": ["C-S1-00-company_background"]})
    raw["conclusions"].append({"text": "Sarvam is a perfect customer.", "basis_claim_ids": []})
    res = review(ReportingReviewAgent, ctx_for("reporting"), raw)
    assert res.decision == Decision.REJECTED and "UNSUPPORTED_CONCLUSION" in codes(res)


def test_report_inconsistent_score_missing_conflict_fake_figure_email(ctx_for, prior):
    raw = prior["reporting"]
    raw["reported_score"] = 91.0
    raw["markdown"] = raw["markdown"].replace("CEO identity", "leadership").replace("## Risks and Uncertainties", "## Risks") + "\nRevenue is $750M. Contact ceo@sarvam.ai [C-S9-99-nope]\n"
    res = review(ReportingReviewAgent, ctx_for("reporting"), raw)
    assert res.decision == Decision.REJECTED
    assert {"SCORE_INCONSISTENT", "CONFLICT_NOT_REPORTED", "UNSUPPORTED_FIGURE", "EMAIL_IN_REPORT", "UNRESOLVED_CITATION", "MISSING_SECTIONS"} <= codes(res)


def test_report_step_without_bda_approval(ctx_for, prior):
    raw = prior["reporting"]; raw["next_steps"][0]["requires_bda_approval"] = False
    assert "STEP_WITHOUT_BDA_APPROVAL" in codes(review(ReportingReviewAgent, ctx_for("reporting"), raw))
