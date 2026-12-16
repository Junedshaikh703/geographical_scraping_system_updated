"""HYPOTHETICAL Ideal Customer Profile + signal rules.

HypotheticalCo is NOT a real company. It exists only so the engine has an explicit, auditable ICP to score against.
The rules map *evidence signals* about the target to *ICP capabilities*. A rule fires only when every `requires`
pattern matches at least one FACT claim, and the rule's inference cites those claims as its basis.
Demand (what the target is observed doing/needing) is kept separate from fit (what the seller can offer).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.config import get_industry_config

from .schemas import ICPProfile

ICP_NAME = "HypotheticalCo ICP v1 (hypothetical, for demonstration)"
ICP_DESCRIPTION = (
    "A B2B technology vendor offering: enterprise AI infrastructure; AI agent development; RAG-based enterprise "
    "solutions; AI integration and deployment; data infrastructure; AI security and evaluation solutions."
)
ICP_CAPABILITIES = [
    "Enterprise AI infrastructure", "AI agent development", "RAG-based enterprise solutions",
    "AI integration and deployment", "Data infrastructure", "AI security and evaluation",
]


@dataclass(frozen=True)
class SignalRule:
    id: str
    kind: str                      # "opportunity" | "pain_point"
    title: str
    capability: str
    fit: str                       # STRONG | MODERATE | WEAK
    requires: tuple[str, ...]      # regexes; each must match some FACT claim text
    rationale: str
    counter: str
    scope: str = "all"             # "official" => discovery stage may only use official-source claims


RULES: list[SignalRule] = [
    SignalRule(
        "R1", "opportunity", "Inference/HPC infrastructure scale-out", "Enterprise AI infrastructure", "MODERATE",
        (r"scale computing infrastructure|computing infrastructure", r"Infrastructure SRE - HPC|Performance Engineer, Inference|Platform Engineer - AI Infrastructure"),
        "Sarvam says it will scale compute with new capital and is hiring HPC SRE, inference-performance and AI-infrastructure engineers, which suggests ongoing infrastructure build-out.",
        "The same hiring suggests an in-house infrastructure team, and NVIDIA is listed as an investor; a third-party infrastructure vendor competes with internal build and existing partners.",
    ),
    SignalRule(
        "R2", "opportunity", "Security hardening for a sovereign, regulated deployment footprint", "AI security and evaluation", "MODERATE",
        (r"Infrastructure Security Engineer \(DevSecOps\)", r"SOC 2|DPDP|data residency"),
        "Sarvam advertises SOC 2 Type II, DPDP compliance and data-residency controls and is recruiting an infrastructure security (DevSecOps) engineer, so security assurance appears to be a visible priority.",
        "A single security hire and existing certifications suggest the capability is being built in-house; no evidence of an outsourced security need.",
    ),
    SignalRule(
        "R3", "opportunity", "Evaluation tooling for model and agent quality", "AI security and evaluation", "WEAK",
        (r"Data Scientist - Evaluations", r"outperformed leading global models|benchmark"),
        "Sarvam is hiring for model evaluation and publicises benchmark claims, so evaluation likely matters to it.",
        "Evaluation is a core research competency for a model builder; demand for an external evaluation vendor is not evidenced.",
    ),
    SignalRule(
        "R4", "opportunity", "Integration/deployment delivery capacity for enterprise rollouts", "AI integration and deployment", "MODERATE",
        (r"forward-deployed engineers", r"over 100 enterprises|expanding deployments|speed up rollouts"),
        "Sarvam is hiring forward-deployed engineers and says it serves 100+ enterprises while speeding up rollouts, which suggests delivery capacity is a growth constraint.",
        "Sarvam positions forward-deployed engineering as a differentiator and is hiring for it directly, so it may not outsource integration. A partner/SI motion (as with HCLTech) is more plausible than a vendor sale.",
    ),
    SignalRule(
        "R5", "opportunity", "Channel / technical partner enablement", "AI integration and deployment", "MODERATE",
        (r"Technical Partner Enablement Manager", r"HCLTech"),
        "Sarvam is hiring a Technical Partner Enablement Manager and is partnering with HCLTech, which suggests an active partner ecosystem.",
        "Partner programs are usually owned by the partner side; the seller would need to join as a delivery or technology partner, not as a customer-vendor.",
    ),
    SignalRule(
        "R6", "opportunity", "Observability and data infrastructure at API scale", "Data infrastructure", "WEAK",
        (r"10 million API calls daily|2 million conversations every day", r"Staff Engineer, API Platform|Staff Engineer - Systems Engineering"),
        "Sarvam reports millions of daily API calls/conversations and is hiring API-platform and systems staff engineers, which implies significant data and telemetry volume.",
        "No evidence about its current data stack or any gap in it; this is an extrapolation from volume only.",
    ),
    SignalRule(
        "R7", "opportunity", "Agent and RAG solutions for Sarvam's own enterprise customers (as reseller/co-delivery)", "AI agent development", "WEAK",
        (r"Arya is an enterprise workflow platform for agents|Work Agents", r"Doc Agents|Document AI"),
        "Sarvam's customers use Sarvam agent and document products; a seller could in principle build domain RAG/agent solutions on top of Sarvam's models for those customers.",
        "Sarvam itself sells agents and document AI, so for the target the seller's agent/RAG offering is a competitor, not a need. The opportunity is channel-style, and it is not demand from Sarvam.",
    ),
    SignalRule(
        "P1", "pain_point", "Scaling enterprise delivery faster than the team can grow", "AI integration and deployment", "WEAK",
        (r"forward-deployed engineers", r"45 open positions|recruiting across functions"),
        "Many open roles (45 positions) alongside forward-deployed hiring is consistent with delivery capacity pressure.",
        "Open roles also reflect healthy growth after a large funding round; pressure is not directly evidenced.",
    ),
    SignalRule(
        "P2", "pain_point", "Compute cost and capacity for frontier model training", "Enterprise AI infrastructure", "WEAK",
        (r"train its next generation of frontier AI models", r"scale computing infrastructure"),
        "Stated plans to train next-generation frontier models and scale compute imply sustained demand for compute capacity.",
        "Sarvam has funding and an NVIDIA relationship; the plan is stated intent, not an unmet need.",
    ),
]

# Weighted criteria; each scored 0-5 by `qualification` rubric. Weights sum to 100.
CRITERIA_WEIGHTS = {
    "industry_fit": 10,
    "business_fit": 15,
    "technical_fit": 15,
    "use_case_fit": 25,
    "commercial_relevance": 10,
    "buy_vs_build_headroom": 25,
}

TIERS = [(75, "HIGH_PRIORITY"), (55, "MEDIUM_QUALIFIED_WITH_CAVEATS"), (35, "LOW_PRIORITY"), (0, "NOT_QUALIFIED")]


def tier_for(score: float) -> str:
    for threshold, name in TIERS:
        if score >= threshold:
            return name
    return "NOT_QUALIFIED"


# =========================================================================
# General B2B ICP & Signal Rules for Dakini Scraped Companies
# =========================================================================

GENERAL_ICP_NAME = "Dakini B2B Growth & Partner ICP v1 (hypothetical, configurable)"
GENERAL_ICP_DESCRIPTION = (
    "A B2B technology and growth solutions vendor offering: AI workflow automation; CRM & lead enrichment integration; "
    "digital marketing & analytics infrastructure; enterprise delivery capacity; multi-location growth enablement; "
    "and compliance/trust readiness."
)
GENERAL_ICP_CAPABILITIES = [
    "AI workflow automation",
    "CRM & lead enrichment integration",
    "Digital marketing & analytics infrastructure",
    "Enterprise delivery capacity",
    "Multi-location growth enablement",
    "Compliance & trust readiness",
]

GENERAL_RULES: list[SignalRule] = [
    SignalRule(
        "G1", "opportunity", "Marketing & lead workflow automation opportunity", "AI workflow automation", "MODERATE",
        (r"\b(seo|ppc|performance marketing|digital marketing|lead generation|social media|content marketing|branding)\b",),
        "Observed service offerings center on digital marketing and demand generation, which suggests workflow automation and reporting tooling could improve delivery margin.",
        "Digital agencies often rely on an existing mix of SaaS tools; external automation is only viable if it integrates without disrupting client retainers.",
    ),
    SignalRule(
        "G2", "opportunity", "CRM & multi-channel lead capture synchronization", "CRM & lead enrichment integration", "MODERATE",
        (r"(whatsapp|mailto:|tel:|phone|\+91|contact|get in touch|inquiry|enquiry)",),
        "Public contact channels (phone/WhatsApp/email/contact forms) suggest active inbound lead capture where structured CRM sync and enrichment may add value.",
        "Inbound volume and current CRM maturity are not observable from public pages alone.",
    ),
    SignalRule(
        "G3", "opportunity", "Multi-city commercial expansion & local presence tooling", "Multi-location growth enablement", "MODERATE",
        (r"\b(headquarters|branch|offices|mumbai|bengaluru|bangalore|delhi|bhubaneswar|hyderabad|pune|chennai|kolkata|india)\b",),
        "Geographic footprint signals suggest multi-region B2B operations that could benefit from localized discovery and regional account tracking.",
        "A listed city presence does not guarantee active multi-region expansion budgets.",
    ),
    SignalRule(
        "G4", "opportunity", "Client portfolio & analytics reporting scale", "Digital marketing & analytics infrastructure", "WEAK",
        (r"\b(clients|portfolio|case studies|brands|roi|analytics|conversion|enterprise|saas|software|solutions)\b",),
        "Public references to client engagements, analytics, or enterprise solutions imply recurring reporting and delivery measurement needs.",
        "Public portfolio pages rarely reveal whether analytics stacks are built internally or already locked into vendor contracts.",
    ),
    SignalRule(
        "G5", "opportunity", "Delivery capacity & talent scaling support", "Enterprise delivery capacity", "MODERATE",
        (r"\b(hiring|careers|openings|team|employees|professionals|specialists|join us)\b",),
        "Signals of active hiring or team scale suggest growing project volume where external automation or co-delivery partnerships could relieve capacity bottlenecks.",
        "Team mentions may simply reflect baseline company profile copy rather than urgent hiring pressure.",
    ),
    SignalRule(
        "G6", "opportunity", "Trust, compliance & security assurance readiness", "Compliance & trust readiness", "WEAK",
        (r"\b(iso|soc 2|dpdp|gdpr|certified|google partner|meta partner|award|established|founded|since)\b",),
        "Certifications, partner badges, or established tenure indicate formal B2B buyer readiness and compliance awareness.",
        "Certifications show baseline hygiene rather than active demand for external compliance vendors.",
    ),
    SignalRule(
        "GP1", "pain_point", "Manual qualification across high-touch inbound & regional outreach", "CRM & lead enrichment integration", "WEAK",
        (r"\b(services|solutions|consulting|agency|company)\b", r"\b(phone|email|contact|\+91)\b"),
        "Service-led B2B firms publishing direct phone/email channels often spend manual BDA effort qualifying inbound and outbound prospects.",
        "Internal qualification workflows and CRM adoption cannot be verified from public website text alone.",
    ),
]


def is_sarvam_target(company: str, website: str = "") -> bool:
    """Return True when the run targets the bundled Sarvam AI corpus/rules."""
    return "sarvam" in (company or "").lower() or "sarvam.ai" in (website or "").lower()


def compute_icp_hash(profile: dict[str, Any] | ICPProfile | None) -> str:
    """Return deterministic SHA-256 short digest for an ICP profile definition."""
    if not profile:
        return "default"
    data = profile.model_dump() if isinstance(profile, ICPProfile) else dict(profile)
    # Exclude volatile display-only timestamps if present
    normalized = {
        "icp_name": data.get("icp_name", ""),
        "industry_category": data.get("industry_category", ""),
        "target_cities": sorted(str(x).lower() for x in (data.get("target_cities") or [])),
        "target_offerings": sorted(str(x).lower() for x in (data.get("target_offerings") or [])),
        "required_signals": sorted(str(x).lower() for x in (data.get("required_signals") or [])),
        "exclusion_signals": sorted(str(x).lower() for x in (data.get("exclusion_signals") or [])),
        "criteria_weights": data.get("criteria_weights") or dict(CRITERIA_WEIGHTS),
    }
    raw = json.dumps(normalized, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def resolve_icp_profile(
    company: str = "",
    website: str = "",
    industry: str = "",
    city: str = "",
    icp_override: dict[str, Any] | None = None,
) -> tuple[ICPProfile, list[SignalRule], dict[str, int]]:
    """Resolve effective ICPProfile, SignalRules, and 100-pt criteria weights for a campaign/run."""
    override = dict(icp_override or {})
    if is_sarvam_target(company, website) and not override.get("required_signals") and not override.get("criteria_weights"):
        prof = ICPProfile(
            icp_id="sarvam_hypothetical_v1",
            icp_name=ICP_NAME,
            description=ICP_DESCRIPTION,
            industry_category=industry or "Enterprise AI",
            target_cities=[city] if city else [],
            target_offerings=list(ICP_CAPABILITIES),
            criteria_weights=dict(CRITERIA_WEIGHTS),
        )
        return prof, list(RULES), dict(CRITERIA_WEIGHTS)

    eff_industry = (override.get("industry_category") or industry or "B2B Services").strip()
    ind_cfg = get_industry_config(eff_industry) if eff_industry else {}
    target_cities = list(override.get("target_cities") or ([city.strip()] if city and city.strip() else []))
    target_offerings = list(
        override.get("target_offerings")
        or ind_cfg.get("service_terms", [])[:6]
        or GENERAL_ICP_CAPABILITIES
    )
    required_signals = [str(s).strip() for s in (override.get("required_signals") or []) if str(s).strip()]
    exclusion_signals = [str(s).strip() for s in (override.get("exclusion_signals") or []) if str(s).strip()]

    # Validate custom criteria weights if provided and summing to 100; otherwise use CRITERIA_WEIGHTS
    raw_weights = override.get("criteria_weights") or {}
    weights = dict(CRITERIA_WEIGHTS)
    if (
        isinstance(raw_weights, dict)
        and set(raw_weights.keys()) == set(CRITERIA_WEIGHTS.keys())
        and all(isinstance(v, (int, float)) and v >= 0 for v in raw_weights.values())
        and round(sum(raw_weights.values())) == 100
    ):
        weights = {k: int(raw_weights[k]) for k in CRITERIA_WEIGHTS}

    icp_name = (
        override.get("icp_name")
        or (f"{eff_industry} Campaign ICP (hypothetical, configurable)" if industry else GENERAL_ICP_NAME)
    )
    icp_desc = override.get("description") or GENERAL_ICP_DESCRIPTION
    icp_id = (override.get("icp_id") or "").strip() or (
        f"camp_{re.sub(r'[^a-z0-9]+', '_', eff_industry.lower()).strip('_') or 'b2b'}"
    )

    profile = ICPProfile(
        icp_id=icp_id,
        icp_name=icp_name,
        description=icp_desc,
        industry_category=eff_industry,
        target_cities=target_cities,
        target_offerings=target_offerings,
        required_signals=required_signals,
        exclusion_signals=exclusion_signals,
        criteria_weights=weights,
    )

    dynamic_rules: list[SignalRule] = list(GENERAL_RULES)
    for idx, sig in enumerate(required_signals[:6], start=1):
        pat = re.escape(sig)
        dynamic_rules.append(
            SignalRule(
                f"C{idx}",
                "opportunity",
                f"Campaign ICP signal matched: {sig}",
                target_offerings[0] if target_offerings else eff_industry,
                "MODERATE",
                (pat,),
                f"Campaign ICP targets companies demonstrating '{sig}'; retrieved facts reference this signal, which suggests potential alignment.",
                f"Mention of '{sig}' in public copy does not prove active budget or vendor need.",
            )
        )
    return profile, dynamic_rules, weights

