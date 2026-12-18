"""Stage 5: Information Verification Agent."""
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
from .base import AgentContext, WorkingAgent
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
