"""Stage 5: Information Verification Agent + its dedicated Verification Review Agent."""
from __future__ import annotations

import re

from ..checks import (
    CRITICAL_FACTS,
    all_conflicts,
    corroborating_sources,
    critical_fact_sources,
    general_critical_fact_sources,
    general_critical_patterns,
)
from ..icp import is_sarvam_target
from ..schemas import ClaimKind, Issue, VerificationOutput, VerifiedItem
from .base import AgentContext, ReviewAgent, WorkingAgent
from .qualification import _claims


def _status_from_sources(store, sources: list[str]) -> str:
    if len(sources) >= 2:
        return "CONFIRMED"
    if len(sources) == 1:
        return "SINGLE_SOURCE_OFFICIAL" if store.docs[sources[0]].source_type == "OFFICIAL" else "SINGLE_SOURCE_PRESS"
    return "UNVERIFIED"


CONF = {"CONFIRMED": 0.9, "SINGLE_SOURCE_OFFICIAL": 0.7, "SINGLE_SOURCE_PRESS": 0.5, "UNVERIFIED": 0.0,
        "CONFLICTING": 0.4, "POSSIBLY_OUTDATED": 0.3, "INFERRED": 0.4}


class VerificationAgent(WorkingAgent):
    name, stage = "information_verification_agent", "verification"

    def run(self, ctx: AgentContext, feedback: list[Issue]) -> VerificationOutput:
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        store = ctx.store
        conflicts = all_conflicts(store)
        conflict_quotes = {v.quote: c.kind for c in conflicts for i, v in enumerate(c.values) if c.kind == "CONTRADICTION" or i == 0}
        claims = _claims(ctx)
        items: list[VerifiedItem] = []
        affected: list[str] = []
        for c in sorted(claims.values(), key=lambda c: c.id):
            if c.kind != ClaimKind.FACT:
                continue
            ev = c.evidence[0]
            others = corroborating_sources(store, ev.source_id, ev.quote)
            srcs = [ev.source_id] + others
            if ev.quote in conflict_quotes:
                status = "CONFLICTING" if conflict_quotes[ev.quote] == "CONTRADICTION" else "POSSIBLY_OUTDATED"
                affected.append(c.id)
                note = "Involved in an unresolved " + ("contradiction between sources." if status == "CONFLICTING" else "staleness question (see conflicts).")
            else:
                status = _status_from_sources(store, srcs)
                note = {"CONFIRMED": f"Corroborated by {len(srcs)} sources.",
                        "SINGLE_SOURCE_OFFICIAL": "Only the company's own page; self-reported.",
                        "SINGLE_SOURCE_PRESS": "Only one external/aggregator source; not independently corroborated.",
                        "UNVERIFIED": "No source."}[status]
            items.append(VerifiedItem(claim_id=c.id, status=status, confidence=CONF[status], corroborating_sources=sorted(set(srcs)), note=note))  # type: ignore[arg-type]
        for key in ("opportunities", "pain_points"):
            for o in ctx.prior.get("research", {}).get(key, []):
                items.append(VerifiedItem(claim_id=o["id"], status="INFERRED", confidence=CONF["INFERRED"], corroborating_sources=[],
                                          note="Business inference from cited facts; not a verified fact."))
        checks = {}
        if sarvam:
            for key in CRITICAL_FACTS:
                checks[key] = _status_from_sources(store, critical_fact_sources(store, key))
        else:
            for key in general_critical_patterns(ctx.company, ctx.city):
                checks[key] = _status_from_sources(store, general_critical_fact_sources(store, key, ctx.company, ctx.city))
        for c in conflicts:
            checks[c.attribute] = "CONFLICTING" if c.kind == "CONTRADICTION" else "POSSIBLY_OUTDATED"
        return VerificationOutput(items=items, conflicts=conflicts, critical_checks=checks, affected_claim_ids=sorted(set(affected)))


class VerificationReviewAgent(ReviewAgent):
    name, stage = "verification_review_agent", "verification"

    def check(self, ctx: AgentContext, out: VerificationOutput):
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        issues, passed = [], []
        store = ctx.store
        truth = all_conflicts(store)
        reported = {c.attribute for c in out.conflicts}
        for c in truth:
            if c.attribute not in reported:
                issues.append(Issue(code="CONFLICT_OMITTED", severity="critical", message=f"Source conflict on {c.attribute!r} was not reported."))
        for c in out.conflicts:
            for v in c.values:
                if not store.url_known(v.source_id, v.url) or not store.has_quote(v.source_id, v.quote):
                    issues.append(Issue(code="UNSUPPORTED_CONFLICT_EVIDENCE", severity="critical", message=f"Conflict {c.attribute!r}: quote/url for {v.source_id} not verifiable."))
            if c.kind == "POSSIBLY_OUTDATED":
                for v in c.values:
                    digits = re.sub(r"[^\d.]", "", v.value.split("M")[0].split("B")[0])
                    if digits and not re.search(r"(?:rais\w*|closed)\s+(?:USD\s+)?\$?\s?" + re.escape(digits), v.quote, re.I):
                        issues.append(Issue(code="WRONG_AMOUNT_IN_CONFLICT", severity="critical", message=f"Conflict {c.attribute!r}: value {v.value!r} is not the amount raised in its quote (planned/target size mistaken for amount raised?)."))
            if c.resolution != "UNRESOLVED":
                issues.append(Issue(code="SILENT_RESOLUTION", severity="critical", message=f"Conflict {c.attribute!r} marked resolved without evidence."))
        if not [i for i in issues if i.code.startswith(("CONFLICT_OMITTED", "UNSUPPORTED_CONFLICT"))]:
            passed.append("conflicts_complete_and_evidenced")
        # recompute critical-check statuses from scratch
        expected_keys = list(CRITICAL_FACTS) if sarvam else list(general_critical_patterns(ctx.company, ctx.city))
        for key in expected_keys:
            if key not in out.critical_checks:
                issues.append(Issue(code="CRITICAL_CHECK_MISSING", severity="major", message=f"Critical fact not assessed: {key}"))
                continue
            srcs = critical_fact_sources(store, key) if sarvam else general_critical_fact_sources(store, key, ctx.company, ctx.city)
            exp = _status_from_sources(store, srcs)
            if out.critical_checks[key] != exp:
                issues.append(Issue(code="STATUS_MISMATCH", severity="critical", message=f"{key!r}: reported {out.critical_checks[key]} but recomputation from sources gives {exp}."))
        # claim-level items
        known = _claims(ctx)
        item_ids = {i.claim_id for i in out.items}
        miss = [c.id for c in known.values() if c.kind == ClaimKind.FACT and c.id not in item_ids]
        if miss:
            issues.append(Issue(code="CLAIMS_NOT_VERIFIED", severity="major", message=f"{len(miss)} FACT claim(s) have no verification item, e.g. {miss[:3]}"))
        else:
            passed.append("every_fact_claim_assessed")
        affected = set(out.affected_claim_ids)
        for i in out.items:
            if i.status == "CONFIRMED":
                if len(i.corroborating_sources) < 2 or any(s not in store.docs for s in i.corroborating_sources):
                    issues.append(Issue(code="CONFIRMED_WITHOUT_EVIDENCE", severity="critical", claim_id=i.claim_id, message="CONFIRMED needs >=2 distinct real sources."))
                else:
                    c = known.get(i.claim_id)
                    if c and c.kind == ClaimKind.FACT:
                        exp = corroborating_sources(store, c.evidence[0].source_id, c.evidence[0].quote)
                        if not set(i.corroborating_sources) - {c.evidence[0].source_id} <= set(exp):
                            issues.append(Issue(code="CORROBORATION_NOT_REPRODUCIBLE", severity="critical", claim_id=i.claim_id, message="Claimed corroborating sources cannot be reproduced."))
            if i.claim_id in affected and i.confidence > 0.6:
                issues.append(Issue(code="OVERCONFIDENT_ON_CONFLICT", severity="major", claim_id=i.claim_id, message="High confidence on a claim involved in a source conflict."))
            if i.claim_id.startswith("OPP-") or i.claim_id.startswith("OPP"):
                if i.status != "INFERRED":
                    issues.append(Issue(code="INFERENCE_NOT_LABELLED", severity="critical", claim_id=i.claim_id, message="Inference presented as verified."))
            if i.confidence > 0.95:
                issues.append(Issue(code="UNREALISTIC_CONFIDENCE", severity="minor", claim_id=i.claim_id, message="Confidence >0.95 is not credible for web-extract evidence."))
        if not any(i.severity in ("critical", "major") for i in issues):
            passed.append("uncertainty_represented")
        return issues, passed
