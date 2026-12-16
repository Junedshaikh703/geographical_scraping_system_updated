"""Unified prospect prioritization combining Dakini scraper readiness and CDE ICP fit.

Clearly separates:
1. `lead_quality_score` (0-100): Dakini geographical, contact reachability, and authority readiness.
2. `cde_score` (0-100): Customer Discovery Engine evidence-grounded ICP fit score.
3. `unified_priority_score` & `priority_band`: Governed prioritization ranking that never treats
   fit as proven purchase intent and never promotes unreviewed or conflicted leads into P1.
"""
from __future__ import annotations

from typing import Any


def compute_unified_priority(
    scraper_score: float | int = 0,
    cde_score: float | None = None,
    cde_tier: str = "",
    bda_status: str = "",
    open_conflicts_count: int = 0,
    lead_quality_reason: str = "",
) -> dict[str, Any]:
    """Compute explainable unified prioritization metrics from scraper and CDE signals."""
    s_score = max(0.0, min(100.0, float(scraper_score or 0.0)))
    status = (bda_status or "").strip().upper()
    conflicts = max(0, int(open_conflicts_count or 0))

    if status == "REJECTED_BY_BDA":
        return {
            "unified_priority_score": 0.0,
            "priority_band": "REJECTED",
            "priority_reason": (
                f"Rejected at BDA review (scraper={s_score:g}/100, cde={cde_score if cde_score is not None else 'n/a'}). "
                "Excluded from active prioritization."
            ),
        }

    if status == "FAILED":
        base = round(s_score * 0.4, 2)
        return {
            "unified_priority_score": base,
            "priority_band": "RESEARCH_FAILED",
            "priority_reason": (
                f"Deep research failed; original scraper lead preserved (scraper={s_score:g}/100 -> preview={base:g}). "
                "Re-run CDE or inspect failure reason."
            ),
        }

    if cde_score is None or not status or status in ("RUNNING", "PENDING"):
        base = round(s_score * 0.4, 2)
        stage_note = "deep discovery in progress" if status in ("RUNNING", "PENDING") else "deep discovery not yet run"
        return {
            "unified_priority_score": base,
            "priority_band": "UNRESEARCHED",
            "priority_reason": (
                f"Ranked on scraper contact/geo readiness only ({s_score:g}/100 -> preview={base:g}); "
                f"{stage_note}. Note: readiness does not reflect ICP fit or buyer intent."
            ),
        }

    c_score = max(0.0, min(100.0, float(cde_score)))
    raw_composite = round((0.35 * s_score) + (0.65 * c_score), 2)

    if status == "NEEDS_HUMAN_REVIEW" or conflicts > 0:
        capped = min(raw_composite, 69.9)
        reasons = []
        if status == "NEEDS_HUMAN_REVIEW":
            reasons.append("stage or final review unresolved")
        if conflicts > 0:
            reasons.append(f"{conflicts} unresolved source conflict(s)")
        return {
            "unified_priority_score": capped,
            "priority_band": "REVIEW_REQUIRED",
            "priority_reason": (
                f"Composite {raw_composite:g}/100 capped at {capped:g} "
                f"(35% scraper={s_score:g} + 65% cde={c_score:g} [{cde_tier or 'UNRATED'}]) because "
                + "; ".join(reasons)
                + ". Human BDA verification required before outreach."
            ),
        }

    if raw_composite >= 70.0 and c_score >= 65.0 and s_score >= 55.0:
        band = "P1_IMMEDIATE"
    elif raw_composite >= 50.0:
        band = "P2_PROMISING"
    else:
        band = "P3_NURTURE"

    approval_note = "BDA-approved" if status == "APPROVED_BY_BDA" else "awaiting BDA sign-off"
    extra = f" | Scraper basis: {lead_quality_reason[:120]}" if lead_quality_reason else ""
    return {
        "unified_priority_score": raw_composite,
        "priority_band": band,
        "priority_reason": (
            f"{band} ({raw_composite:g}/100 = 35% scraper={s_score:g} + 65% cde={c_score:g} [{cde_tier or 'UNRATED'}], "
            f"{approval_note}). Reflects evidence-backed operational/ICP fit, not verified purchase intent.{extra}"
        ),
    }
