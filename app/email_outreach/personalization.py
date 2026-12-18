"""Personalization Context Builder combining Geographical Scraper + CDE Deep Research."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, get_company_by_id, get_company_evidence

from .models import EvidenceCitation


def _parse_services(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            return [s.strip() for s in raw.split(",") if s.strip()]
    return []


def _clean_role_label(raw_title: str) -> str:
    """Strip CDE source markers like 'CEO (D1); co-founder (D2)' into concise clean title."""
    if not raw_title:
        return ""
    first_part = raw_title.split(";")[0].strip()
    return re.sub(r"\s*\([A-Z]+\d+\)\s*", "", first_part).strip()


def _looks_like_valid_person_name(name: str) -> bool:
    clean = (name or "").strip()
    if not clean or len(clean) < 3:
        return False
    parts = clean.split()
    if len(parts) < 2 or len(parts) > 4:
        return False
    bad = {"team", "admin", "support", "contact", "sales", "info", "office", "agency", "company", "unknown"}
    if any(p.lower() in bad for p in parts):
        return False
    return True


def _load_latest_completed_cde_run(
    company_id: str,
    website: str = "",
    db_path: str = DATABASE_PATH,
) -> Optional[dict[str, Any]]:
    """Fetch the latest COMPLETED CDE run state from `cde_runs` without mutating CDE state."""
    clean_cid = (company_id or "").strip()
    clean_web = (website or "").strip().lower().rstrip("/")
    if not clean_cid and not clean_web:
        return None

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = []
            if clean_cid:
                rows = conn.execute(
                    """
                    SELECT run_id, company_id, website, status, reported_score, reported_tier, state_json, updated_at
                    FROM cde_runs
                    WHERE company_id = ? AND status = 'COMPLETED'
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """,
                    (clean_cid,),
                ).fetchall()
            if not rows and clean_web:
                rows = conn.execute(
                    """
                    SELECT run_id, company_id, website, status, reported_score, reported_tier, state_json, updated_at
                    FROM cde_runs
                    WHERE LOWER(RTRIM(website, '/')) = ? AND status = 'COMPLETED'
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """,
                    (clean_web,),
                ).fetchall()
        finally:
            conn.close()

    if not rows:
        return None

    row = dict(rows[0])
    try:
        state = json.loads(row.get("state_json") or "{}")
    except Exception:
        state = {}
    return {
        "run_id": row.get("run_id", ""),
        "reported_score": row.get("reported_score"),
        "reported_tier": row.get("reported_tier", ""),
        "state": state,
    }


def validate_sender_profile(sender_profile: dict[str, Any]) -> None:
    """Verify the sender business profile contains authentic required info (never invent it)."""
    required_labels = [
        ("sender_name", "Sender name"),
        ("sender_email", "Sender email address"),
        ("company_name", "Sender company name"),
    ]
    missing = [label for key, label in required_labels if not str(sender_profile.get(key) or "").strip()]
    has_offering = bool(
        str(sender_profile.get("products_services") or "").strip()
        or str(sender_profile.get("value_proposition") or "").strip()
        or str(sender_profile.get("company_description") or "").strip()
    )
    if not has_offering:
        missing.append("Products/services offered or business value proposition")
    if missing:
        raise ValueError(
            "Incomplete sender profile. Configure sender business details before generating emails: "
            + ", ".join(missing)
        )


def build_personalization_context(
    company_id: str,
    sender_profile: dict[str, Any],
    campaign_config: Optional[dict[str, Any]] = None,
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Assemble grounded personalization context from Scraper DB + Evidence + CDE Research."""
    validate_sender_profile(sender_profile)
    company = get_company_by_id(company_id, db_path=db_path)
    if not company:
        raise ValueError(f"Company '{company_id}' not found in master companies table.")

    company_ev = get_company_evidence(company_id, db_path=db_path)
    cde_bundle = _load_latest_completed_cde_run(
        company_id=company_id,
        website=company.get("website", ""),
        db_path=db_path,
    )

    services = _parse_services(company.get("services"))
    citations: list[EvidenceCitation] = []
    seen_quotes: set[str] = set()

    def _add_citation(source_type: str, source_id: str, field_name: str, url: str, quote: str) -> None:
        q = " ".join(str(quote or "").split()).strip()
        if not q or q.lower() in seen_quotes:
            return
        seen_quotes.add(q.lower())
        citations.append(
            EvidenceCitation(
                source_type=source_type,
                source_id=source_id,
                field_name=field_name,
                url=url or company.get("website", ""),
                quote=q[:360],
            )
        )

    for idx, ev in enumerate(company_ev, start=1):
        _add_citation(
            source_type="scraper",
            source_id=f"SCR-{ev.get('evidence_id', idx)}",
            field_name=str(ev.get("field_name") or "general"),
            url=str(ev.get("source_url") or company.get("website") or ""),
            quote=str(ev.get("evidence_excerpt") or f"{ev.get('field_name')}: {ev.get('field_value')}"),
        )

    # Extract CDE findings when available
    cde_available = False
    cde_run_id = ""
    cde_score = company.get("cde_score")
    cde_tier = company.get("cde_tier") or ""
    cde_products: list[str] = []
    cde_business_model = ""
    cde_industry = ""
    cde_opportunities: list[dict[str, Any]] = []
    cde_pain_points: list[dict[str, Any]] = []
    cde_conflicts: list[dict[str, Any]] = []
    cde_uncertainties: list[str] = []
    cde_report_excerpt = ""
    verified_dm_name = ""
    verified_dm_role = ""
    dm_conflict_detected = False

    if cde_bundle:
        cde_available = True
        cde_run_id = cde_bundle.get("run_id", "")
        if cde_bundle.get("reported_score") is not None:
            cde_score = cde_bundle["reported_score"]
        if cde_bundle.get("reported_tier"):
            cde_tier = cde_bundle["reported_tier"]

        stages = (cde_bundle.get("state") or {}).get("stages") or {}
        disc_out = (stages.get("discovery") or {}).get("approved_output") or {}
        res_out = (stages.get("research") or {}).get("approved_output") or {}
        dm_out = (stages.get("decision_makers") or {}).get("approved_output") or {}
        qual_out = (stages.get("qualification") or {}).get("approved_output") or {}
        ver_out = (stages.get("verification") or {}).get("approved_output") or {}
        rep_out = (stages.get("reporting") or {}).get("approved_output") or {}

        cde_products = [str(p).strip() for p in (disc_out.get("products") or []) if str(p).strip()]
        cde_business_model = str(disc_out.get("business_model") or "").strip()
        cde_industry = str(disc_out.get("industry") or "").strip()
        affected_ids = set(ver_out.get("affected_claim_ids") or [])
        ver_status_map = {
            item.get("claim_id"): item
            for item in (ver_out.get("items") or [])
            if item.get("claim_id")
        }

        for cl in (disc_out.get("claims") or []) + (res_out.get("claims") or []):
            cid = str(cl.get("id") or "")
            if not cid or cid in affected_ids:
                continue
            if str(cl.get("kind") or "").upper() != "FACT":
                continue
            v_item = ver_status_map.get(cid, {})
            if v_item.get("status") in ("CONFLICTING", "POSSIBLY_OUTDATED", "UNVERIFIED"):
                continue
            ev_list = cl.get("evidence") or []
            if ev_list:
                first_ev = ev_list[0]
                _add_citation(
                    source_type="cde_claim",
                    source_id=cid,
                    field_name=str(cl.get("topic") or "research"),
                    url=str(first_ev.get("url") or company.get("website") or ""),
                    quote=str(first_ev.get("quote") or cl.get("text") or ""),
                )

        for opp in res_out.get("opportunities") or []:
            cde_opportunities.append({
                "id": opp.get("id", ""),
                "title": opp.get("title", ""),
                "icp_capability": opp.get("icp_capability", ""),
                "fit": opp.get("fit", "WEAK"),
                "rationale": opp.get("rationale", ""),
                "basis_claim_ids": opp.get("basis_claim_ids") or [],
                "is_inference": True,
            })

        for pain in res_out.get("pain_points") or []:
            cde_pain_points.append({
                "id": pain.get("id", ""),
                "title": pain.get("title", ""),
                "rationale": pain.get("rationale", ""),
                "basis_claim_ids": pain.get("basis_claim_ids") or [],
                "is_inference": True,
            })

        for conf in ver_out.get("conflicts") or []:
            cde_conflicts.append({
                "attribute": conf.get("attribute", ""),
                "kind": conf.get("kind", ""),
                "note": conf.get("note", ""),
            })
            if "ceo" in str(conf.get("attribute", "")).lower() or "identity" in str(conf.get("attribute", "")).lower():
                dm_conflict_detected = True

        for flag in res_out.get("flags") or []:
            cde_uncertainties.append(str(flag))
        for gap in qual_out.get("fit_gaps") or []:
            cde_uncertainties.append(str(gap))

        # Select verified decision maker ONLY when not conflicted
        people = dm_out.get("people") or []
        if people:
            non_conflicted = [p for p in people if not p.get("title_conflict") and _looks_like_valid_person_name(p.get("name", ""))]
            if non_conflicted and not dm_conflict_detected:
                top = non_conflicted[0]
                verified_dm_name = top.get("name", "").strip()
                verified_dm_role = _clean_role_label(top.get("title", ""))
            elif any(p.get("title_conflict") for p in people):
                dm_conflict_detected = True

        md_text = str(rep_out.get("markdown") or "").strip()
        if md_text:
            cde_report_excerpt = md_text[:1200]

    # Fallback to scraper-extracted decision maker ONLY if no CDE conflict detected and name looks valid
    if not verified_dm_name and not dm_conflict_detected:
        raw_cp = str(company.get("contact_person") or "").strip()
        raw_cr = str(company.get("contact_role") or "").strip()
        if _looks_like_valid_person_name(raw_cp):
            verified_dm_name = raw_cp
            verified_dm_role = raw_cr

    camp_cfg = dict(campaign_config or {})
    merged_offerings = list(dict.fromkeys(cde_products + services))
    if not merged_offerings and company.get("industry_subcategory"):
        merged_offerings = [company["industry_subcategory"]]

    return {
        "company": {
            "company_id": company.get("company_id", ""),
            "company_name": company.get("company_name", ""),
            "industry_category": company.get("industry_category", ""),
            "industry_subcategory": company.get("industry_subcategory", ""),
            "city": company.get("city", ""),
            "state": company.get("state", ""),
            "locality": company.get("locality", ""),
            "location_type": company.get("location_type", ""),
            "website": company.get("website", ""),
            "email": company.get("email", ""),
            "phone": company.get("phone", ""),
            "company_size": company.get("company_size", "unknown"),
            "company_age": company.get("company_age", "unknown"),
            "services": services,
            "lead_quality_score": int(company.get("lead_quality_score") or 0),
            "unified_priority_score": company.get("unified_priority_score"),
            "priority_band": company.get("priority_band", ""),
        },
        "decision_maker": {
            "verified": bool(verified_dm_name),
            "name": verified_dm_name,
            "role": verified_dm_role,
            "conflict_detected": dm_conflict_detected,
            "greeting_mode": "named_decision_maker" if verified_dm_name else "company_level",
        },
        "cde_research": {
            "available": cde_available,
            "cde_run_id": cde_run_id,
            "cde_score": cde_score,
            "cde_tier": cde_tier,
            "industry": cde_industry,
            "business_model": cde_business_model,
            "products": cde_products,
            "inferred_opportunities": cde_opportunities,
            "inferred_pain_points": cde_pain_points,
            "conflicts": cde_conflicts,
            "uncertainties": cde_uncertainties[:6],
            "report_excerpt": cde_report_excerpt,
        },
        "offerings_observed": merged_offerings[:8],
        "evidence_citations": [c.model_dump() for c in citations[:12]],
        "sender": {
            "sender_name": sender_profile.get("sender_name", ""),
            "sender_email": sender_profile.get("sender_email", ""),
            "company_name": sender_profile.get("company_name", ""),
            "company_website": sender_profile.get("company_website", ""),
            "designation": sender_profile.get("designation", ""),
            "company_description": sender_profile.get("company_description", ""),
            "products_services": sender_profile.get("products_services", ""),
            "usp": sender_profile.get("usp", ""),
            "target_customer_profile": sender_profile.get("target_customer_profile", ""),
            "value_proposition": (
                camp_cfg.get("value_proposition")
                or sender_profile.get("value_proposition")
                or sender_profile.get("usp")
                or ""
            ),
            "promoted_offering": (
                camp_cfg.get("promoted_offering")
                or sender_profile.get("products_services")
                or ""
            ),
            "preferred_tone": (
                camp_cfg.get("email_tone")
                or sender_profile.get("preferred_tone")
                or "professional"
            ),
            "call_to_action": camp_cfg.get("call_to_action") or "Open to a brief 15-minute intro call next week to see if this fits your workflow?",
            "default_signature": sender_profile.get("default_signature", ""),
        },
        "campaign": {
            "campaign_name": camp_cfg.get("campaign_name", ""),
            "objective": camp_cfg.get("objective", ""),
        },
    }
