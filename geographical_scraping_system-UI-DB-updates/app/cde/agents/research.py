"""Stage 2: Company Research Agent + its dedicated Research Review Agent."""
from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel, Field

from ..checks import all_conflicts
from ..icp import GENERAL_ICP_CAPABILITIES, GENERAL_RULES, is_sarvam_target, resolve_icp_profile
from ..llm import LLMUnavailable, NullProvider
from ..schemas import Claim, ClaimKind, Issue, Opportunity, ResearchOutput
from .base import ABSOLUTES, HEDGES, AgentContext, ReviewAgent, WorkingAgent, verify_claims
from .discovery import drop_flagged
from .extract import (
    GENERAL_REQUIRED_TOPICS,
    GENERAL_TOPICS,
    REQUIRED_TOPICS,
    build_pool,
    run_rules,
    select,
    to_opportunity,
)

SELF_REPORTED = re.compile(r"reported to|reports |reported |claims|says it|says |states it|according to the article|without independent verification|plans to|aims", re.I)


def _llm_synthesize_opportunities(
    ctx: AgentContext,
    claims: list[Claim],
    existing_opps: list[Opportunity],
    capabilities: list[str],
) -> tuple[list[Opportunity], str | None]:
    """Optional evidence-gated LLM synthesis of additional hedged B2B opportunities."""
    if isinstance(ctx.llm, NullProvider):
        return [], None
    facts = [c for c in claims if c.kind == ClaimKind.FACT]
    if not facts:
        return [], None
    fact_ids = {c.id for c in facts}
    existing_titles = {o.title.lower() for o in existing_opps}

    class _DraftOpp(BaseModel):
        title: str
        icp_capability: str
        fit: str = "WEAK"
        rationale: str
        basis_claim_ids: list[str] = Field(min_length=1)
        counter_considerations: str

    class _DraftBatch(BaseModel):
        opportunities: list[_DraftOpp] = Field(default_factory=list)

    fact_lines = "\n".join(f"[{c.id}] ({c.topic}): {c.text[:220]}" for c in facts[:20])
    prompt = (
        f"Company: {ctx.company} ({ctx.city or 'India'}, {ctx.industry or 'B2B'})\n"
        f"ICP Capabilities: {', '.join(capabilities[:6])}\n"
        f"Verified FACT claims:\n{fact_lines}\n"
        "Propose at most 2 cautious, hedged B2B opportunity hypotheses citing ONLY existing [C-...] IDs above."
    )
    sys_msg = (
        "You are a factual B2B research analyst. Use hedged wording (may/could/suggests), "
        "never present hypotheses as guaranteed demand, include counter_considerations, "
        "and set fit to WEAK or MODERATE."
    )
    try:
        batch = ctx.llm.structured(_DraftBatch, sys_msg, prompt)
    except LLMUnavailable as exc:
        return [], f"LLM_ENRICHMENT_SKIPPED: {exc}"
    except Exception as exc:
        return [], f"LLM_ENRICHMENT_SKIPPED: {exc}"

    out: list[Opportunity] = []
    for idx, item in enumerate(batch.opportunities[:2], start=1):
        valid_ids = [b for b in item.basis_claim_ids if b in fact_ids]
        if not valid_ids:
            continue
        if not item.title.strip() or item.title.strip().lower() in existing_titles:
            continue
        if ABSOLUTES.search(item.rationale) or not item.counter_considerations.strip():
            continue
        rationale = item.rationale.strip()
        if not HEDGES.search(rationale):
            rationale = f"Public evidence suggests {rationale[0].lower() + rationale[1:]}" if len(rationale) > 1 else rationale
        fit_val = item.fit.upper() if item.fit.upper() in ("MODERATE", "WEAK") else "WEAK"
        cap_val = item.icp_capability.strip() or (capabilities[0] if capabilities else "AI workflow automation")
        out.append(
            Opportunity(
                id=f"OPP-LLM{idx}",
                title=item.title.strip()[:120],
                icp_capability=cap_val[:80],
                fit=fit_val,  # type: ignore[arg-type]
                rationale=rationale,
                basis_claim_ids=valid_ids,
                counter_considerations=item.counter_considerations.strip(),
            )
        )
    return out, None


class ResearchAgent(WorkingAgent):
    name, stage = "company_research_agent", "research"

    def run(self, ctx: AgentContext, feedback: list[Issue]) -> ResearchOutput:
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        profile, dyn_rules, _ = resolve_icp_profile(
            company=ctx.company,
            website=ctx.website,
            industry=ctx.industry,
            city=ctx.city,
            icp_override=ctx.icp_profile or None,
        )
        topic_map = None if sarvam else GENERAL_TOPICS
        req_topics = REQUIRED_TOPICS if sarvam else GENERAL_REQUIRED_TOPICS
        rule_set = None if sarvam else dyn_rules

        pool = build_pool(ctx.store, topics=topic_map, ensure_nonempty=not sarvam)
        per_topic = ctx.settings.max_claims_per_topic
        widen = {i.code.split(":", 1)[1] for i in feedback if i.code.startswith("MISSING_TOPIC:")}
        claims = select(pool, ctx.store, per_topic, topics=topic_map)
        for t in widen:  # rework: take more evidence for topics the reviewer said were thin
            have = {c.id for c in claims}
            claims += [c for c in pool if c.topic == t and c.id not in have]

        # Ensure every source doc in the store has at least one selected claim when feasible
        if not sarvam:
            used_srcs = {c.evidence[0].source_id for c in claims if c.evidence}
            have = {c.id for c in claims}
            for sid in sorted(ctx.store.docs):
                if sid not in used_srcs:
                    extra = next((c for c in pool if c.evidence and c.evidence[0].source_id == sid and c.id not in have), None)
                    if extra:
                        claims.append(extra)
                        have.add(extra.id)
                        used_srcs.add(sid)

        fired = run_rules(pool, ("opportunity", "pain_point"), rules=rule_set)
        have = {c.id for c in claims}
        for _, basis in fired:
            for bid in basis:
                if bid not in have:
                    claims.append(next(c for c in pool if c.id == bid))
                    have.add(bid)
        claims = drop_flagged(claims, feedback)
        opps = [to_opportunity(r, b) for r, b in fired if r.kind == "opportunity"]
        pains = [to_opportunity(r, b) for r, b in fired if r.kind == "pain_point"]

        llm_note: str | None = None
        if not sarvam:
            extra_opps, llm_note = _llm_synthesize_opportunities(ctx, claims, opps, profile.target_offerings or GENERAL_ICP_CAPABILITIES)
            opps.extend(extra_opps)

        if not sarvam and not opps and claims:
            opps = [
                Opportunity(
                    id="OPP-G0",
                    title="Baseline B2B workflow & CRM enablement evaluation",
                    icp_capability=GENERAL_ICP_CAPABILITIES[0],
                    fit="WEAK",
                    rationale=f"Retrieved evidence shows active commercial operations for {ctx.company}, which could make workflow or CRM tooling relevant to evaluate.",
                    basis_claim_ids=[claims[0].id],
                    counter_considerations="Public pages provide limited operational depth; actual buyer need is not established.",
                )
            ]

        covered = sorted({c.topic for c in claims})
        unknowns = [f"No evidence retrieved for topic: {t}" for t in req_topics if t not in covered]
        if sarvam:
            unknowns += [
                "Enterprise-tier (non-API) pricing: not found in retrieved sources.",
                "Sarvam's internal technology stack and vendor relationships beyond those named in sources: not found in retrieved sources.",
            ]
        else:
            unknowns += [
                f"{ctx.company} pricing, retainer terms, and internal software stack: not found in retrieved sources.",
                f"Active procurement intent or vendor budget at {ctx.company}: not evidenced in public pages.",
            ]

        flags = [f"{c.kind}: {c.attribute} - {c.note}" for c in all_conflicts(ctx.store)]
        sr = [c.id for c in claims if SELF_REPORTED.search(c.text)]
        if sr:
            flags.append(f"SELF_REPORTED_OR_UNVERIFIED: {len(sr)} claim(s) are the company's own statements, stated plans, or reported without independent verification (e.g. {', '.join(sr[:3])}).")
        if not sarvam and not any(d.source_type == "PRESS" for d in ctx.store.docs.values()):
            flags.append("NO_PRESS_CORROBORATION: Research rests on official website pages and Dakini database records only; no independent press coverage was retrieved.")
        if llm_note:
            flags.append(llm_note)
        for excl in profile.exclusion_signals:
            hit = next((c.id for c in claims if re.search(rf"\b{re.escape(excl)}\b", c.text, re.I)), None)
            if hit:
                flags.append(f"EXCLUSION_SIGNAL_DETECTED: Campaign exclusion '{excl}' matched fact [{hit}].")
        today = date.today()
        for d in ctx.store.docs.values():
            if d.published_date and (today - d.published_date).days > ctx.settings.stale_days:
                flags.append(f"STALE_SOURCE: {d.source_id} published {d.published_date}")
        return ResearchOutput(claims=claims, opportunities=opps, pain_points=pains, topics_covered=covered, unknowns=unknowns,
                              flags=flags, sources_used=sorted({c.evidence[0].source_id for c in claims}))


class ResearchReviewAgent(ReviewAgent):
    name, stage = "research_review_agent", "research"

    def check(self, ctx: AgentContext, out: ResearchOutput):
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        topic_map = None if sarvam else GENERAL_TOPICS
        req_topics = REQUIRED_TOPICS if sarvam else GENERAL_REQUIRED_TOPICS

        issues, passed = [], []
        ci, facts, ok = verify_claims(out.claims, ctx)
        issues += ci
        if facts and ok == facts:
            passed.append("all_fact_claims_verified")
        # source quality / diversity (recomputed from claims' actual sources)
        srcs = {c.evidence[0].source_id for c in out.claims if c.evidence}
        types = {ctx.store.docs[s].source_type for s in srcs if s in ctx.store.docs}
        min_sources = 3 if (sarvam or len(ctx.store.docs) >= 3) else max(1, len(ctx.store.docs))
        if len(srcs) < min_sources:
            issues.append(Issue(code="INSUFFICIENT_SOURCES", severity="major", message=f"Only {len(srcs)} distinct source(s) used; need at least {min_sources}."))
        else:
            passed.append(f"source_diversity>={min_sources}")
        if "OFFICIAL" not in types:
            issues.append(Issue(code="NO_OFFICIAL_SOURCE", severity="major", message="No official source among claims."))
        if "PRESS" not in types and any(d.source_type == "PRESS" for d in ctx.store.docs.values()):
            issues.append(Issue(code="NO_INDEPENDENT_SOURCE", severity="major", message="Independent (press) sources exist in the store but none were used."))
        elif "PRESS" in types:
            passed.append("independent_source_used")
        # topic coverage: a missing topic is only acceptable if the store truly has nothing for it
        pool_topics = {c.topic for c in build_pool(ctx.store, topics=topic_map, ensure_nonempty=not sarvam)}
        covered = {c.topic for c in out.claims}
        for t in req_topics:
            if t not in covered:
                if t in pool_topics:
                    issues.append(Issue(code=f"MISSING_TOPIC:{t}", severity="major", message=f"Topic {t!r} has evidence in the store but is absent from the output."))
                elif not any(t in u for u in out.unknowns):
                    issues.append(Issue(code=f"UNDECLARED_UNKNOWN:{t}", severity="major", message=f"Topic {t!r} has no evidence and is not declared in unknowns."))
        if all(t in covered or t not in pool_topics for t in req_topics):
            passed.append("topic_coverage_complete_given_store")
        # contradictions / outdated info must be flagged
        for c in all_conflicts(ctx.store):
            if not any(c.attribute in f for f in out.flags):
                issues.append(Issue(code="UNFLAGGED_CONTRADICTION", severity="major", message=f"Detected {c.kind} on {c.attribute!r} but the research output does not flag it."))
        # inference hygiene
        have = {c.id for c in out.claims}
        for o in out.opportunities + out.pain_points:
            if any(b not in have for b in o.basis_claim_ids):
                issues.append(Issue(code="DANGLING_BASIS", severity="major", message=f"{o.id} cites claims missing from output."))
            if not o.counter_considerations.strip():
                issues.append(Issue(code="NO_COUNTER_CONSIDERATION", severity="major", message=f"{o.id} has no counter-considerations."))
            if ABSOLUTES.search(o.rationale):
                issues.append(Issue(code="ASSUMPTION_PRESENTED_AS_FACT", severity="critical", message=f"{o.id} rationale uses absolute language."))
            elif not HEDGES.search(o.rationale):
                issues.append(Issue(code="UNHEDGED_INFERENCE", severity="minor", message=f"{o.id} rationale is not hedged."))
            if any(c.id in o.basis_claim_ids and c.kind != ClaimKind.FACT for c in out.claims):
                issues.append(Issue(code="INFERENCE_BASED_ON_NON_FACT", severity="major", message=f"{o.id} rests on a non-FACT claim."))
        for c in out.claims:
            if c.kind == ClaimKind.INFERENCE and not HEDGES.search(c.text):
                issues.append(Issue(code="UNHEDGED_INFERENCE", severity="minor", claim_id=c.id, message="Inference claim not hedged."))
        return issues, passed
