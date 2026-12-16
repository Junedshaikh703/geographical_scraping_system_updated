"""Stage 4: Lead Qualification Agent + its dedicated Qualification Review Agent.

Scoring is a transparent, deterministic rubric. Every criterion cites the FACT claims that earned its points.
"""
from __future__ import annotations

import re

from ..icp import CRITERIA_WEIGHTS, GENERAL_ICP_NAME, ICP_NAME, is_sarvam_target, resolve_icp_profile, tier_for
from ..schemas import Claim, ClaimKind, CriterionScore, Issue, QualificationOutput
from .base import AgentContext, ReviewAgent, WorkingAgent

VENDOR_DEMAND = re.compile(r"\bRFP\b|seeking (?:a )?vendor|procure|vendor selection|tender", re.I)

# criterion -> list of (points, regex over claim text, label). Points are summed (capped at 5). `buy_vs_build_headroom` starts at 5 and subtracts.
RUBRIC: dict[str, list[tuple[float, str, str]]] = {
    "industry_fit": [
        (2.0, r"Indian company building sovereign AI|foundation models", "builds foundation models / AI platform"),
        (1.0, r"Sarvam 105B|Sarvam 30B|Bulbul|Saaras|Mayura", "ships multiple production models"),
        (1.0, r"Voice Agents|Arya|Doc Agents|Work Agents", "sells enterprise AI applications"),
        (1.0, r"Tata Capital|SBI Life|Ministry of Agriculture|CRED", "enterprise/government deployments"),
    ],
    "business_fit": [
        (1.0, r"Tata Capital|SBI Life", "named enterprise customers"),
        (1.0, r"CRED|IDFC|LIC|Ministry of Agriculture", "additional enterprise/government customers"),
        (1.0, r"over 100 enterprises", "100+ enterprise/government customers"),
        (1.0, r"Series B", "Series B funding signals scale"),
        (1.0, r"on-prem, cloud, or edge|on-prem", "flexible enterprise deployment"),
    ],
    "technical_fit": [
        (1.0, r"Performance Engineer, Inference|Infrastructure SRE - HPC|Platform Engineer - AI Infrastructure", "hiring for inference/HPC/AI infrastructure"),
        (1.0, r"10 million API calls daily|2 million conversations every day", "high-volume API/conversation traffic"),
        (1.0, r"scale computing infrastructure", "stated plan to scale compute"),
        (1.0, r"SOC 2|DPDP|data residency", "compliance/security requirements"),
        (1.0, r"on-prem, cloud, or edge|Sarvam Edge|On-Device & Edge", "multi-environment deployment (cloud/on-prem/edge)"),
    ],
    "commercial_relevance": [
        (2.0, r"\$234", "recent large funding round (Series B first close)"),
        (1.0, r"\$1\.5 (?:Bn|billion)", "valuation disclosed"),
        (1.0, r"chief business officer", "new CBO to lead enterprise/government business"),
        (1.0, r"HCLTech", "strategic partner/investor with enterprise reach"),
    ],
}
BUILD_PENALTIES: list[tuple[float, str, str]] = [
    (1.0, r"Performance Engineer, Inference|Infrastructure SRE - HPC|Platform Engineer - AI Infrastructure", "hiring its own infrastructure/HPC team"),
    (1.0, r"Infrastructure Security Engineer \(DevSecOps\)", "hiring its own infrastructure-security engineer"),
    (1.0, r"Data Scientist - Evaluations", "hiring its own evaluation team"),
    (1.0, r"Arya is an enterprise workflow platform for agents|Doc Agents", "sells competing agent/document-AI products"),
    (1.0, r"NVIDIA", "NVIDIA listed as investor (likely preferred infrastructure supplier)"),
    (0.5, r"forward-deployed engineers", "builds integration capability in-house (forward-deployed engineers)"),
]

GENERAL_RUBRIC: dict[str, list[tuple[float, str, str]]] = {
    "industry_fit": [
        (2.0, r"\b(?:digital marketing|seo|performance marketing|software|saas|healthcare|real estate|consulting|agency)\b", "core B2B vertical alignment"),
        (1.5, r"\b(?:services?|solutions?|offerings?|platform|products?)\b", "defined commercial service catalog"),
        (1.5, r"\b(?:b2b|enterprise|clients?|brands?|roi|growth)\b", "B2B commercial positioning"),
    ],
    "business_fit": [
        (2.0, r"\b(?:headquarters|branch|offices|india|mumbai|bengaluru|delhi|bhubaneswar|hyderabad|pune|chennai|kolkata)\b", "verified Indian geographic footprint"),
        (1.5, r"\b(?:founded|established|since|years|team of|employees|professionals)\b", "operational longevity / team profile"),
        (1.5, r"\b(?:clients?|portfolio|case stud(?:y|ies)|trusted by|partners?)\b", "documented client / partner portfolio"),
    ],
    "technical_fit": [
        (2.0, r"\b(?:analytics|automation|crm|api|cloud|ai|software|google partner|meta partner|seo|ppc)\b", "digital/technical tooling footprint"),
        (1.5, r"\b(?:whatsapp|mailto:|tel:|phone|\+91)\b", "multi-channel direct customer contact infrastructure"),
        (1.5, r"\b(?:iso|soc 2|dpdp|gdpr|certified|privacy)\b", "compliance / certification readiness"),
    ],
    "commercial_relevance": [
        (2.0, r"(?:\+91|phone|tel:|whatsapp)", "verified direct phone reachability"),
        (1.5, r"(?:@|mailto:|email)", "verified business email contact"),
        (1.5, r"\b(?:hiring|careers|openings|founder|ceo|managing director|director)\b", "identified leadership or growth activity"),
    ],
}

GENERAL_BUILD_PENALTIES: list[tuple[float, str, str]] = [
    (1.0, r"\b(?:we build custom ai|in-house automation platform|proprietary software platform)\b", "indicates in-house platform engineering"),
    (0.5, r"\b(?:full-stack engineering team|in-house devops)\b", "maintains internal engineering/delivery staff"),
]

OPP_POINTS = {"STRONG": 2.0, "MODERATE": 1.0, "WEAK": 0.5}


def _claims(ctx: AgentContext) -> dict[str, Claim]:
    out: dict[str, Claim] = {}
    for st in ("discovery", "research"):
        for c in ctx.prior.get(st, {}).get("claims", []):
            cl = Claim.model_validate(c)
            out[cl.id] = cl
    return out


def _criterion_status(score: float, basis: list[str], had_facts: bool) -> str:
    if score >= 3.5 and basis:
        return "MET"
    if score >= 1.5:
        return "PARTIAL"
    if basis:
        return "UNMET"
    return "UNKNOWN"


def _score_with_rubric(
    ctx: AgentContext,
    rubric: dict[str, list[tuple[float, str, str]]],
    penalties: list[tuple[float, str, str]],
    sarvam: bool = True,
    weights: dict[str, int] | None = None,
    dynamic_industry_pats: list[tuple[float, str, str]] | None = None,
    dynamic_geo_pats: list[tuple[float, str, str]] | None = None,
    exclusion_signals: list[str] | None = None,
) -> tuple[list[CriterionScore], dict[str, Claim], bool]:
    w = weights or CRITERIA_WEIGHTS
    claims = _claims(ctx)
    facts = [c for c in sorted(claims.values(), key=lambda c: c.id) if c.kind == ClaimKind.FACT]

    def match(pat: str) -> str | None:
        return next((c.id for c in facts if re.search(pat, c.text, re.I)), None)

    crit: list[CriterionScore] = []
    for name in ("industry_fit", "business_fit", "technical_fit"):
        pts, basis, why = 0.0, [], []
        entries = list(rubric[name])
        if name == "industry_fit" and dynamic_industry_pats:
            entries = list(dynamic_industry_pats) + entries
        elif name == "business_fit" and dynamic_geo_pats:
            entries = list(dynamic_geo_pats) + entries
        for p, pat, label in entries:
            cid = match(pat)
            if cid:
                pts += p
                basis.append(cid)
                why.append(f"+{p:g} {label}")
        sc = min(5.0, pts)
        ub = list(dict.fromkeys(basis))
        crit.append(CriterionScore(
            name=name,
            weight=w[name],
            score=sc,
            status=_criterion_status(sc, ub, bool(facts)),
            rationale="; ".join(why) or "No supporting evidence found.",
            basis_claim_ids=ub,
        ))

    opps = ctx.prior.get("research", {}).get("opportunities", [])
    raw = sum(OPP_POINTS[o["fit"]] for o in opps)
    explicit = any(VENDOR_DEMAND.search(c.text) for c in facts)
    cap = 5.0 if explicit else 3.0
    uc = min(5.0, raw, cap)
    basis = sorted({b for o in opps for b in o["basis_claim_ids"]})
    crit.append(CriterionScore(
        name="use_case_fit",
        weight=w["use_case_fit"],
        score=uc,
        status=_criterion_status(uc, basis, bool(facts)),
        rationale=f"{len(opps)} inferred opportunities worth {raw:g} pts; capped at {cap:g} because " +
                  ("explicit vendor-demand evidence exists." if explicit else f"no retrieved source states that {ctx.company} is seeking a vendor or procuring these capabilities (all opportunities are inferences)."),
        basis_claim_ids=basis,
    ))

    pts, basis, why = 0.0, [], []
    for p, pat, label in rubric["commercial_relevance"]:
        cid = match(pat)
        if cid:
            pts += p
            basis.append(cid)
            why.append(f"+{p:g} {label}")
    sc = min(5.0, pts)
    ub = list(dict.fromkeys(basis))
    crit.append(CriterionScore(
        name="commercial_relevance",
        weight=w["commercial_relevance"],
        score=sc,
        status=_criterion_status(sc, ub, bool(facts)),
        rationale="; ".join(why) or "No supporting evidence found.",
        basis_claim_ids=ub,
    ))

    pen, basis, why = 0.0, [], []
    for p, pat, label in penalties:
        cid = match(pat)
        if cid:
            pen += p
            basis.append(cid)
            why.append(f"-{p:g} {label}")
    for excl in (exclusion_signals or []):
        cid = match(rf"\b{re.escape(excl)}\b")
        if cid:
            pen += 1.5
            basis.append(cid)
            why.append(f"-1.5 campaign exclusion signal ({excl})")

    if sarvam:
        headroom_score = max(0.0, 5.0 - pen)
        headroom_rationale = "Starts at 5; " + ("; ".join(why) if why else "no build-in-house signals found.")
    elif not facts:
        headroom_score = 0.0
        headroom_rationale = "No factual claims available to evaluate buy-vs-build headroom."
    else:
        base_headroom = 3.5
        svc_cid = match(r"\b(?:agency|consultancy|consulting|marketing|services?)\b")
        if svc_cid:
            base_headroom = 4.0
            basis.append(svc_cid)
            why.insert(0, "service-led commercial profile (+0.5 headroom)")
        else:
            basis.append(facts[0].id)
            why.insert(0, "baseline profile shows no internal platform build-out")
        headroom_score = max(0.0, min(5.0, base_headroom - pen))
        headroom_rationale = f"Baseline {base_headroom:g}; " + "; ".join(why)

    ub = list(dict.fromkeys(basis))
    crit.append(CriterionScore(
        name="buy_vs_build_headroom",
        weight=w["buy_vs_build_headroom"],
        score=headroom_score,
        status=_criterion_status(headroom_score, ub, bool(facts)),
        rationale=headroom_rationale,
        basis_claim_ids=ub,
    ))
    return crit, claims, explicit


def score_icp(ctx: AgentContext) -> tuple[list[CriterionScore], dict[str, Claim], bool]:
    profile, _, weights = resolve_icp_profile(
        company=ctx.company,
        website=ctx.website,
        industry=ctx.industry,
        city=ctx.city,
        icp_override=ctx.icp_profile or None,
    )
    if is_sarvam_target(ctx.company, ctx.website) and not (ctx.icp_profile or {}).get("criteria_weights"):
        return _score_with_rubric(ctx, RUBRIC, BUILD_PENALTIES, sarvam=True, weights=weights)

    dyn_ind: list[tuple[float, str, str]] = []
    if profile.industry_category and profile.industry_category.lower() not in ("general b2b", "b2b services"):
        dyn_ind.append((2.0, re.escape(profile.industry_category), f"matches campaign target vertical ({profile.industry_category})"))
    for tok in (profile.required_signals or [])[:4]:
        dyn_ind.append((1.0, re.escape(tok), f"campaign ICP signal ({tok})"))

    dyn_geo: list[tuple[float, str, str]] = []
    if profile.target_cities:
        city_pat = "|".join(re.escape(c) for c in profile.target_cities if c.strip())
        if city_pat:
            dyn_geo.append((1.5, rf"\b(?:{city_pat})\b", f"matches campaign geography ({', '.join(profile.target_cities[:3])})"))

    return _score_with_rubric(
        ctx,
        GENERAL_RUBRIC,
        GENERAL_BUILD_PENALTIES,
        sarvam=False,
        weights=weights,
        dynamic_industry_pats=dyn_ind,
        dynamic_geo_pats=dyn_geo,
        exclusion_signals=profile.exclusion_signals,
    )


def total(crit: list[CriterionScore]) -> float:
    return round(sum(c.weight * c.score / 5 for c in crit), 2)


class QualificationAgent(WorkingAgent):
    name, stage = "lead_qualification_agent", "qualification"

    def run(self, ctx: AgentContext, feedback: list[Issue]) -> QualificationOutput:
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        crit, claims, explicit = score_icp(ctx)
        t = total(crit)
        gaps = [c.rationale for c in crit if c.name == "buy_vs_build_headroom"]
        if sarvam:
            gaps.append("Sarvam sells agent, document-AI and voice products itself, so the ICP's agent/RAG offering competes with Sarvam's own products rather than meeting a stated need.")
        if not explicit:
            gaps.append(f"No retrieved source shows {ctx.company} seeking external vendors for any ICP capability.")
        unc = [f for f in ctx.prior.get("research", {}).get("flags", [])] or ["None flagged by research."]
        unc.append("Score rests on public-web evidence only; internal priorities, budgets and procurement processes are unknown.")
        profile, _, _ = resolve_icp_profile(ctx.company, ctx.website, ctx.industry, ctx.city, ctx.icp_profile or None)
        icp_label = ICP_NAME if sarvam else profile.icp_name
        seller_label = "HypotheticalCo's" if sarvam else "the hypothetical ICP's"
        return QualificationOutput(
            icp_name=icp_label, criteria=crit, total_score=t, tier=tier_for(t), fit_gaps=gaps, uncertainties=unc,
            demand_vs_capability_note=(f"The ICP is hypothetical. Fit scores describe where {seller_label} capabilities could map onto {ctx.company}'s observable activity. "
                                       f"They are not evidence of {ctx.company}'s demand; demand is evidenced only where a FACT claim shows {ctx.company} hiring, planning or stating a need."))


class QualificationReviewAgent(ReviewAgent):
    name, stage = "qualification_review_agent", "qualification"

    def check(self, ctx: AgentContext, out: QualificationOutput):
        _, _, expected_weights = resolve_icp_profile(
            ctx.company, ctx.website, ctx.industry, ctx.city, ctx.icp_profile or None
        )
        issues, passed = [], []
        by = {c.name: c for c in out.criteria}
        if set(by) != set(expected_weights) or len(by) != len(out.criteria):
            issues.append(Issue(code="CRITERIA_MISMATCH", severity="critical", message=f"Criteria {sorted(by)} differ from the ICP definition {sorted(expected_weights)}."))
        else:
            passed.append("criteria_match_icp")
        for c in out.criteria:
            if c.name in expected_weights and c.weight != expected_weights[c.name]:
                issues.append(Issue(code="WEIGHT_TAMPERED", severity="critical", message=f"{c.name}: weight {c.weight} != ICP weight {expected_weights[c.name]}."))
        calc = total(out.criteria)
        if abs(calc - out.total_score) > 0.05:
            issues.append(Issue(code="ARITHMETIC_ERROR", severity="critical", message=f"Reported total {out.total_score} != recomputed {calc}."))
        else:
            passed.append("arithmetic_correct")
        if out.tier != tier_for(out.total_score):
            issues.append(Issue(code="TIER_MISMATCH", severity="major", message=f"Tier {out.tier} inconsistent with score {out.total_score} (expected {tier_for(out.total_score)})."))
        known = _claims(ctx)
        for c in out.criteria:
            if not c.rationale.strip():
                issues.append(Issue(code="NO_RATIONALE", severity="major", message=f"{c.name} has no rationale."))
            missing = [b for b in c.basis_claim_ids if b not in known]
            if missing:
                issues.append(Issue(code="UNKNOWN_BASIS_CLAIM", severity="critical", message=f"{c.name} cites claims not in approved upstream outputs: {missing[:3]}"))
            if c.score >= 4 and not any(b in known and known[b].kind == ClaimKind.FACT for b in c.basis_claim_ids):
                issues.append(Issue(code="UNSUPPORTED_HIGH_SCORE", severity="critical", message=f"{c.name} scored {c.score} with no FACT claim in its basis."))
            if c.score > 0 and c.name != "use_case_fit" and not c.basis_claim_ids:
                issues.append(Issue(code="SCORE_WITHOUT_BASIS", severity="major", message=f"{c.name} has points but no cited evidence."))
        # independent re-score against the rubric
        crit, _, explicit = score_icp(ctx)
        for c in crit:
            got = by.get(c.name)
            if got and abs(got.score - c.score) > 0.5:
                issues.append(Issue(code="RUBRIC_DEVIATION", severity="major", message=f"{c.name}: reported {got.score}, rubric re-score gives {c.score}."))
        uc = by.get("use_case_fit")
        if uc and not explicit and uc.score > 3:
            issues.append(Issue(code="DEMAND_NOT_EVIDENCED", severity="critical", message="use_case_fit > 3 without any explicit vendor-demand evidence (capability conflated with demand)."))
        if "hypothetical" not in out.demand_vs_capability_note.lower():
            issues.append(Issue(code="ICP_NOT_LABELLED_HYPOTHETICAL", severity="major", message="Note must label the ICP as hypothetical and separate demand from capability."))
        if not out.fit_gaps or not out.uncertainties:
            issues.append(Issue(code="NO_GAPS_OR_UNCERTAINTIES", severity="major", message="Fit gaps and uncertainties must be stated."))
        if all(c.score >= 4.5 for c in out.criteria):
            issues.append(Issue(code="IMPLAUSIBLY_PERFECT", severity="major", message="Every criterion near maximum; likely uncritical scoring."))
        if not any(i.severity in ("critical", "major") for i in issues):
            passed.append("rubric_rescore_consistent")
        return issues, passed
