"""Typed contracts between agents. Every agent output and every review decision is validated against these."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ClaimKind(str, Enum):
    FACT = "FACT"            # directly supported by a quote from a retrieved source
    INFERENCE = "INFERENCE"  # business reasoning; must cite basis claims, never presented as fact
    UNKNOWN = "UNKNOWN"      # information that could not be found/verified


class Evidence(BaseModel):
    source_id: str
    url: str
    quote: str = Field(min_length=10)


class Claim(BaseModel):
    id: str
    topic: str
    text: str = Field(min_length=5)
    kind: ClaimKind
    evidence: list[Evidence] = Field(default_factory=list)
    basis_claim_ids: list[str] = Field(default_factory=list)


class Issue(BaseModel):
    code: str                       # e.g. AGENT_ERROR, SOURCE_UNAVAILABLE
    severity: Literal["critical", "major", "minor"]
    message: str
    claim_id: str | None = None


# ---------- stage outputs ----------
class Opportunity(BaseModel):
    id: str
    title: str
    icp_capability: str
    fit: Literal["STRONG", "MODERATE", "WEAK"]
    rationale: str
    basis_claim_ids: list[str] = Field(min_length=1)
    counter_considerations: str


class DiscoveryOutput(BaseModel):
    company_name: str
    official_website: str
    industry: str
    business_model: str
    claims: list[Claim]
    products: list[str]
    opportunities: list[Opportunity]
    missing_information: list[str] = Field(default_factory=list)
    sources_used: list[str]


class ResearchOutput(BaseModel):
    claims: list[Claim]
    opportunities: list[Opportunity]
    pain_points: list[Opportunity]
    topics_covered: list[str]
    unknowns: list[str]
    flags: list[str] = Field(default_factory=list)  # contradictions / staleness noticed during research
    sources_used: list[str]


class Contact(BaseModel):
    email: str | None = None
    phone: str | None = None
    evidence_quote: str | None = None


class Person(BaseModel):
    name: str
    title: str
    relevance: Literal["HIGH", "MEDIUM", "LOW"]
    relevance_reason: str
    evidence: list[Evidence] = Field(min_length=1)
    contact: Contact = Field(default_factory=Contact)
    title_conflict: bool = False


class DecisionMakerOutput(BaseModel):
    people: list[Person]
    rejected_candidates: list[str] = Field(default_factory=list)  # "name: reason"
    unknowns: list[str]


class CriterionScore(BaseModel):
    name: str
    weight: float
    score: float = Field(ge=0, le=5)
    status: Literal["MET", "PARTIAL", "UNMET", "UNKNOWN"] = "UNKNOWN"
    rationale: str
    basis_claim_ids: list[str]


class ICPProfile(BaseModel):
    icp_id: str = "dakini_b2b_v1"
    icp_name: str = "Dakini B2B Growth & Partner ICP v1 (hypothetical, configurable)"
    description: str = ""
    industry_category: str = ""
    target_cities: list[str] = Field(default_factory=list)
    target_offerings: list[str] = Field(default_factory=list)
    required_signals: list[str] = Field(default_factory=list)
    exclusion_signals: list[str] = Field(default_factory=list)
    criteria_weights: dict[str, int] = Field(default_factory=dict)


class QualificationOutput(BaseModel):
    icp_name: str
    criteria: list[CriterionScore]
    total_score: float = Field(ge=0, le=100)
    tier: str
    fit_gaps: list[str]
    uncertainties: list[str]
    demand_vs_capability_note: str


class ConflictValue(BaseModel):
    value: str
    source_id: str
    url: str
    quote: str


class Conflict(BaseModel):
    attribute: str
    kind: Literal["CONTRADICTION", "POSSIBLY_OUTDATED"]
    values: list[ConflictValue] = Field(min_length=2)
    resolution: Literal["UNRESOLVED"] = "UNRESOLVED"
    note: str


class VerifiedItem(BaseModel):
    claim_id: str
    status: Literal["CONFIRMED", "SINGLE_SOURCE_OFFICIAL", "SINGLE_SOURCE_PRESS", "CONFLICTING", "POSSIBLY_OUTDATED", "INFERRED", "UNVERIFIED"]
    confidence: float = Field(ge=0, le=1)
    corroborating_sources: list[str]
    note: str = ""


class VerificationOutput(BaseModel):
    items: list[VerifiedItem]
    conflicts: list[Conflict]
    critical_checks: dict[str, str]  # attribute -> status
    affected_claim_ids: list[str] = Field(default_factory=list)  # claims touched by a conflict


class Conclusion(BaseModel):
    text: str
    basis_claim_ids: list[str]


class NextStep(BaseModel):
    id: str
    action: str


class ReportOutput(BaseModel):
    markdown: str
    sections: list[str]
    conclusions: list[Conclusion]
    next_steps: list[NextStep]
    cited_claim_ids: list[str]
    reported_score: float
    reported_tier: str


STAGES = ["discovery", "research", "decision_makers", "qualification", "verification", "reporting"]

STAGE_SCHEMAS: dict[str, type[BaseModel]] = {
    "discovery": DiscoveryOutput,
    "research": ResearchOutput,
    "decision_makers": DecisionMakerOutput,
    "qualification": QualificationOutput,
    "verification": VerificationOutput,
    "reporting": ReportOutput,
}


class Attempt(BaseModel):
    n: int
    output: dict | None = None
    error: str | None = None            # execution / schema failure of the working agent
    started_at: datetime
    work_seconds: float = 0.0


class StageState(BaseModel):
    name: str
    status: Literal["PENDING", "IN_PROGRESS", "COMPLETED", "FAILED"] = "PENDING"
    phase: Literal["WORK", "DONE"] = "WORK"
    attempts: list[Attempt] = Field(default_factory=list)
    max_retries: int = 2
    failure_reason: str | None = None
    approved_output: dict | None = None
    pending_feedback: list[Issue] = Field(default_factory=list)
    cycle_start: int = 0

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_legacy_stage_status(cls, v: Any) -> Any:
        if isinstance(v, str):
            u = v.upper()
            if u == "APPROVED":
                return "COMPLETED"
            if u == "NEEDS_HUMAN_REVIEW":
                return "FAILED"
        return v

    @field_validator("phase", mode="before")
    @classmethod
    def _normalize_legacy_phase(cls, v: Any) -> Any:
        if isinstance(v, str) and v.upper() == "REVIEW":
            return "DONE"
        return v


class WorkflowState(BaseModel):
    run_id: str
    company: str
    website: str
    instruction: str = ""
    company_id: str = ""
    city: str = ""
    industry: str = ""
    research_provider: str = ""
    campaign_id: str = ""
    icp_id: str = ""
    icp_hash: str = ""
    icp_profile: dict[str, Any] = Field(default_factory=dict)
    tenant_id: str = "default"
    status: Literal["RUNNING", "COMPLETED", "FAILED"] = "RUNNING"
    current_stage: str | None = None
    stages: dict[str, StageState] = Field(default_factory=dict)
    open_issues: list[Issue] = Field(default_factory=list)
    executed_actions: list[dict[str, Any]] = Field(default_factory=list)
    llm_calls: int = 0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    unified_priority_score: float | None = None
    priority_band: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    route: str = "start"
    _deduplicated: bool = PrivateAttr(default=False)

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_legacy_run_status(cls, v: Any) -> Any:
        if isinstance(v, str):
            u = v.upper()
            if u in ("AWAITING_BDA", "APPROVED_BY_BDA", "REJECTED_BY_BDA"):
                return "COMPLETED"
            if u == "NEEDS_HUMAN_REVIEW":
                return "FAILED"
        return v
