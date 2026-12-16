"""Human-in-the-loop gate. The engine contains NO outreach/email code; consequential actions
(such as `export_report` or `NS-CRM` CRM synchronization) are blocked until the BDA has approved both the report
and the specific next step."""
from __future__ import annotations

from typing import Callable

from .schemas import WorkflowState


class ApprovalRequired(Exception):
    pass


class ActionGate:
    def __init__(self, handlers: dict[str, Callable[[WorkflowState], str]] | None = None):
        self.handlers = handlers or {}

    def execute(self, wf: WorkflowState, step_id: str, actor: str) -> str:
        if wf.status != "APPROVED_BY_BDA":
            raise ApprovalRequired(f"Run is {wf.status}; the BDA has not approved the report.")
        last = wf.bda_decisions[-1]
        if not last.next_step_decisions.get(step_id):
            raise ApprovalRequired(f"Next step {step_id} was not explicitly approved by the BDA.")
        handler = self.handlers.get(step_id)
        if handler is None:
            raise ApprovalRequired(f"No automated handler exists for {step_id}; it is a manual BDA action.")
        return handler(wf)


def build_dakini_action_gate(db_path: str) -> ActionGate:
    """Create an ActionGate wired to Dakini's CRM & persistence layer for BDA-approved dispatches."""

    def _crm_sync_handler(wf: WorkflowState) -> str:
        from app.services.crm_service import export_city_leads_to_all_destinations
        from app.services.persistence import find_company_by_website_or_name, get_company_by_id, list_crm_destinations

        company_rec = None
        if wf.company_id:
            company_rec = get_company_by_id(wf.company_id, db_path=db_path)
        if not company_rec:
            company_rec = find_company_by_website_or_name(website=wf.website, company_name=wf.company, db_path=db_path)

        rep = wf.stages.get("reporting")
        qual = wf.stages.get("qualification")
        rep_out = (rep.approved_output if rep else None) or {}
        qual_out = (qual.approved_output if qual else None) or {}
        dm_out = (wf.stages.get("decision_makers").approved_output if wf.stages.get("decision_makers") else None) or {}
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
            return f"BDA approval recorded for {wf.company} (no active CRM destinations configured for {city_for_crm})."

        results = export_city_leads_to_all_destinations(
            city=city_for_crm,
            leads=[lead_payload],
            limit=1,
            trigger_type="bda_approved_cde",
            db_path=db_path,
        )
        ok_count = sum(1 for r in results if r.get("success"))
        return f"Dispatched BDA-approved profile for {wf.company} to {ok_count}/{len(results)} CRM destination(s)."

    return ActionGate({"NS-CRM": _crm_sync_handler})
