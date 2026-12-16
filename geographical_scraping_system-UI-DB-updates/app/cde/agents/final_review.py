"""Final Action Review Agent: reviews the WHOLE workflow. Separate from every stage reviewer and from the BDA."""
from __future__ import annotations

import re

from ..icp import is_sarvam_target
from ..schemas import STAGES, Decision, FinalReviewOutput, Issue, WorkflowState
from .base import AgentContext


class FinalActionReviewAgent:
    name = "final_action_review_agent"

    def review_workflow(self, wf: WorkflowState, ctx: AgentContext) -> FinalReviewOutput:
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        block: list[Issue] = []
        warn: list[Issue] = []
        summary: dict[str, str] = {}
        for s in STAGES:
            st = wf.stages.get(s)
            if st is None or st.status != "APPROVED" or st.approved_output is None:
                block.append(Issue(code=f"STAGE_NOT_APPROVED:{s}", severity="critical", message=f"Stage {s} is {st.status if st else 'missing'}; mandatory stage did not pass review."))
                summary[s] = st.status if st else "MISSING"
                continue
            last = st.attempts[-1]
            if not last.review or last.review.decision != Decision.APPROVED or last.output != st.approved_output:
                block.append(Issue(code=f"TRACE_INCONSISTENT:{s}", severity="critical", message=f"Stage {s}: approved output is not the output its reviewer approved."))
            summary[s] = f"APPROVED after {len(st.attempts)} attempt(s); reviewer={last.review.reviewer if last.review else 'n/a'}"
            if len(st.attempts) > 1:
                warn.append(Issue(code=f"REWORK_OCCURRED:{s}", severity="minor", message=f"Stage {s} needed {len(st.attempts)} attempts."))
            minors = [i for i in (last.review.issues if last.review else []) if i.severity == "minor"]
            if minors:
                warn.append(Issue(code=f"MINOR_ISSUES:{s}", severity="minor", message=f"{len(minors)} minor reviewer issue(s) accepted at {s}: {sorted({i.code for i in minors})}"))
        if not block:
            P = {s: wf.stages[s].approved_output for s in STAGES}
            rep, qual, ver = P["reporting"], P["qualification"], P["verification"]
            if abs(rep["reported_score"] - qual["total_score"]) > 0.01:
                block.append(Issue(code="REWORK:reporting", severity="critical", message="Report score differs from the approved qualification score."))
            for c in ver["conflicts"]:
                if c["attribute"] not in rep["markdown"]:
                    block.append(Issue(code="REWORK:reporting", severity="critical", message=f"Unresolved source conflict on {c['attribute']!r} is absent from the report."))
            raw_corpus = " ".join(d.text for d in ctx.store.docs.values()).lower()
            for em in set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", rep["markdown"])):
                if sarvam or em.lower() not in raw_corpus:
                    block.append(Issue(code="REWORK:reporting", severity="critical", message="Report contains an email address although none were verified."))
                    break
            if any(not s["requires_bda_approval"] for s in rep["next_steps"]):
                block.append(Issue(code="REWORK:reporting", severity="critical", message="A next step is not gated behind BDA approval."))
            for p in P["decision_makers"]["people"]:
                if p["contact"]["email"] or p["contact"]["phone"]:
                    warn.append(Issue(code="CONTACT_PRESENT", severity="minor", message=f"{p['name']} has contact data; ensure it is source-verified."))
            contested = set(ver["affected_claim_ids"])
            used = {b for c in qual["criteria"] for b in c["basis_claim_ids"]}
            if used & contested:
                warn.append(Issue(code="SCORE_USES_CONTESTED_FACTS", severity="major", message=f"Score cites contested claims: {sorted(used & contested)}"))
            if any(d.fidelity_note for d in ctx.store.docs.values()):
                warn.append(Issue(code="EXTRACT_FIDELITY", severity="minor", message="Sources are extracted page text/summaries, not raw HTML; quotes were verified against those extracts."))
            if ver["conflicts"]:
                warn.append(Issue(code="OPEN_CONFLICTS", severity="major", message=f"{len(ver['conflicts'])} source conflict(s) remain UNRESOLVED and are disclosed in the report for the BDA."))
        return FinalReviewOutput(ready_for_bda=not block, blocking_issues=block, warnings=warn, stage_summary=summary)
