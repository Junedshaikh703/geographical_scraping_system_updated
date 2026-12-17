"""Direct CRM synchronization for Customer Discovery Engine runs."""
from __future__ import annotations

from .schemas import WorkflowState


def sync_run_to_crm(wf: WorkflowState, db_path: str) -> str:
    """Push an enriched discovery profile & qualification report directly to registered Dakini CRM destinations."""
    from app.services.crm_service import export_city_leads_to_all_destinations
    from app.services.persistence import (
        find_company_by_website_or_name,
        get_company_by_id,
        list_crm_destinations,
    )

    company_rec = None
    if wf.company_id:
        company_rec = get_company_by_id(wf.company_id, db_path=db_path)
    if not company_rec:
        company_rec = find_company_by_website_or_name(
            website=wf.website,
            company_name=wf.company,
            db_path=db_path,
        )

    rep = wf.stages.get("reporting")
    qual = wf.stages.get("qualification")
    dm = wf.stages.get("decision_makers")
    rep_out = (rep.approved_output if rep else None) or {}
    qual_out = (qual.approved_output if qual else None) or {}
    dm_out = (dm.approved_output if dm else None) or {}
    top_dm = (dm_out.get("people") or [{}])[0]

    lead_payload = dict(company_rec or {})
    lead_payload.update({
        "company_id": wf.company_id or lead_payload.get("company_id", ""),
        "company_name": wf.company,
        "website": wf.website,
        "city": wf.city or lead_payload.get("city", ""),
        "industry_category": wf.industry or lead_payload.get("industry_category", "Digital Marketing"),
        "contact_person": lead_payload.get("contact_person") or top_dm.get("name", ""),
        "contact_role": lead_payload.get("contact_role") or top_dm.get("title", ""),
        "cde_run_id": wf.run_id,
        "bda_status": wf.status,
        "cde_score": rep_out.get("reported_score", qual_out.get("total_score", 0)),
        "cde_tier": rep_out.get("reported_tier", qual_out.get("tier", "")),
        "cde_report_summary": (rep_out.get("markdown") or "")[:1500],
    })

    city_for_crm = lead_payload.get("city") or wf.city or "*"
    destinations = list_crm_destinations(city=city_for_crm, active_only=True, db_path=db_path)
    if not destinations:
        return f"No active CRM destinations configured for {city_for_crm}. Configure a CRM webhook in Dakini Scraper to push {wf.company}."

    results = export_city_leads_to_all_destinations(
        city=city_for_crm,
        leads=[lead_payload],
        limit=1,
        trigger_type="cde_crm_sync",
        db_path=db_path,
    )
    ok_count = sum(1 for r in results if r.get("success"))
    return f"Synced discovery profile for {wf.company} to {ok_count}/{len(results)} CRM destination(s)."
