"""Evaluation metrics computed from the persisted workflow state and event trace. Nothing here is estimated or hard-coded."""
from __future__ import annotations

import random
import statistics

from .agents.base import AgentContext, verify_claims
from .agents.extract import GENERAL_REQUIRED_TOPICS, REQUIRED_TOPICS
from .agents.qualification import score_icp, total
from .icp import is_sarvam_target
from .schemas import STAGES, Claim, ClaimKind, WorkflowState


def qualification_consistency(ctx: AgentContext, n: int = 5, seed: int = 7) -> dict:
    """Re-score with the upstream claim/opportunity order shuffled n times; a stable rubric yields zero spread."""
    rng = random.Random(seed)
    totals = []
    for _ in range(n):
        prior = {k: dict(v) for k, v in ctx.prior.items()}
        for st in ("discovery", "research"):
            cl = list(prior[st]["claims"])
            rng.shuffle(cl)
            prior[st]["claims"] = cl
        opp = list(prior["research"]["opportunities"])
        rng.shuffle(opp)
        prior["research"]["opportunities"] = opp
        c2 = AgentContext(
            ctx.company,
            ctx.website,
            ctx.store,
            ctx.settings,
            ctx.llm,
            prior,
            city=ctx.city,
            industry=ctx.industry,
            company_id=ctx.company_id,
            campaign_id=ctx.campaign_id,
            icp_id=ctx.icp_id,
            icp_profile=ctx.icp_profile,
            tenant_id=ctx.tenant_id,
        )
        totals.append(total(score_icp(c2)[0]))
    return {"runs": n, "scores": totals, "stdev": statistics.pstdev(totals), "consistent": len(set(totals)) == 1}


def compute_metrics(wf: WorkflowState, events: list[dict], ctx: AgentContext, llm_usage=None, wall_seconds: float | None = None) -> dict:
    stages = [wf.stages[s] for s in STAGES if s in wf.stages]
    attempts = [a for st in stages for a in st.attempts]
    ok_attempts = [a for a in attempts if a.output is not None and a.error is None]
    reviews = [a.review for a in attempts if a.review]
    first_reviews = [st.attempts[0].review for st in stages if st.attempts and st.attempts[0].review]
    ran = [st for st in stages if st.attempts]
    reworked = [st for st in ran if len(st.attempts) > 1]
    approved = [st for st in stages if st.status == "APPROVED"]

    # independent re-verification of every FACT claim in the approved discovery/research outputs
    facts = bad = 0
    for s in ("discovery", "research"):
        out = wf.stages[s].approved_output if s in wf.stages else None
        if out:
            cl = [Claim.model_validate(c) for c in out["claims"]]
            _, f, ok = verify_claims(cl, ctx)
            facts += f
            bad += f - ok
    ver = wf.stages["verification"].approved_output
    items = [i for i in (ver["items"] if ver else []) if i["status"] != "INFERRED"]
    corroborated = sum(1 for i in items if i["status"] == "CONFIRMED")
    res = wf.stages["research"].approved_output
    topics = set(res["topics_covered"]) if res else set()
    req_topics = set(REQUIRED_TOPICS if is_sarvam_target(ctx.company, ctx.website) else GENERAL_REQUIRED_TOPICS)
    used_sources = {c["evidence"][0]["source_id"] for s in ("discovery", "research") if wf.stages[s].approved_output for c in wf.stages[s].approved_output["claims"]}
    first_unsupported = sum(1 for r in first_reviews for i in r.issues if i.code.startswith("UNSUPPORTED") or i.code in ("UNKNOWN_SOURCE", "URL_MISMATCH"))

    m = {
        "agent_task_success_rate": round(len(ok_attempts) / len(attempts), 3) if attempts else None,
        "review_approval_rate": round(sum(r.decision.value == "APPROVED" for r in reviews) / len(reviews), 3) if reviews else None,
        "first_pass_approval_rate": round(sum(r.decision.value == "APPROVED" for r in first_reviews) / len(first_reviews), 3) if first_reviews else None,
        "rework_rate": round(len(reworked) / len(ran), 3) if ran else None,
        "total_retries": len(attempts) - len(ran),
        "attempts_per_stage": {st.name: len(st.attempts) for st in stages},
        "unsupported_claim_rate": round(bad / facts, 4) if facts else None,
        "unsupported_claim_issues_at_first_review": first_unsupported,
        "fact_claims_reverified": facts,
        "source_coverage": {
            "fact_claims_with_verified_quote": f"{facts - bad}/{facts}",
            "claims_corroborated_by_2plus_sources": f"{corroborated}/{len(items)}" if items else "n/a",
            "corroboration_rate": round(corroborated / len(items), 3) if items else None,
            "distinct_sources_cited": f"{len(used_sources)}/{len(ctx.store.docs)}",
        },
        "research_completeness": {"topics_covered": f"{len(topics & req_topics)}/{len(req_topics)}",
                                  "ratio": round(len(topics & req_topics) / len(req_topics), 3),
                                  "missing": sorted(req_topics - topics)},
        "workflow_completed": wf.status in ("AWAITING_BDA", "APPROVED_BY_BDA", "REJECTED_BY_BDA"),
        "stages_approved": f"{len(approved)}/{len(STAGES)}",
        "latency_seconds": {
            "per_stage_work": {st.name: round(sum(a.work_seconds for a in st.attempts), 4) for st in stages},
            "per_stage_review": {st.name: round(sum(a.review_seconds for a in st.attempts), 4) for st in stages},
            "total_agent_seconds": round(sum(a.work_seconds + a.review_seconds for a in attempts), 4),
            "wall_clock_seconds": round(wall_seconds, 3) if wall_seconds is not None else None,
        },
    }
    if ver:
        m["qualification_consistency"] = qualification_consistency(ctx)
    calls = wf.llm_calls if wf.llm_calls else (llm_usage.calls if llm_usage else 0)
    in_tok = wf.llm_input_tokens if wf.llm_calls else (llm_usage.input_tokens if llm_usage else 0)
    out_tok = wf.llm_output_tokens if wf.llm_calls else (llm_usage.output_tokens if llm_usage else 0)
    cost_est = (
        wf.estimated_cost_usd
        if wf.llm_calls
        else (llm_usage.cost(ctx.settings.price_in_per_mtok, ctx.settings.price_out_per_mtok) if llm_usage else 0.0)
    )
    m["tokens_and_cost"] = ({"llm_calls": 0, "note": "No LLM provider was configured; all agent logic was deterministic, so tokens and cost are zero by construction."}
                            if calls == 0 else {"llm_calls": calls, "input_tokens": in_tok, "output_tokens": out_tok,
                                                "estimated_cost_usd": cost_est})
    return m
