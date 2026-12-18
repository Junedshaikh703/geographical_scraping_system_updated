"""FastAPI router for AI-Powered Personalized Email Outreach (/api/email/*)."""
from __future__ import annotations

import hmac
import html
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .email_campaign import (
    approve_or_reject_campaign_emails,
    approve_or_reject_message,
    create_outreach_campaign,
    edit_email_message_content,
    generate_emails_for_campaign,
    regenerate_single_email,
)
from .email_service import EmailOutreachService, get_email_service
from .email_suppression import add_suppression, list_suppressions, process_unsubscribe_token, remove_suppression
from .email_tracking import export_campaign_results_csv, get_campaign_analytics, list_email_events
from .email_validation import query_leads_for_outreach
from .followups import (
    cancel_followup,
    list_followups,
    mark_reply_detected,
    prepare_followup_draft,
    schedule_followups_for_campaign,
)
from .models import (
    AutomationRuleCreate,
    EmailCampaignApprovalRequest,
    EmailCampaignCreate,
    EmailCampaignSendRequest,
    EmailGenerateRequest,
    EmailMessageApprovalRequest,
    EmailMessageUpdate,
    FollowupReplyDetectedRequest,
    FollowupScheduleRequest,
    SenderProfileCreate,
    SenderProfileUpdate,
    SuppressionCreateRequest,
    TestConnectionRequest,
)
from .persistence import (
    delete_sender_profile,
    get_email_campaign,
    get_email_message,
    get_sender_profile,
    list_automation_rules,
    list_campaign_messages,
    list_email_campaigns,
    list_sender_profiles,
    save_automation_rule,
    save_sender_profile,
)

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _extract_token(request: Request) -> str:
    header_key = (request.headers.get("X-Outreach-API-Key") or "").strip()
    if header_key:
        return header_key
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _client_is_loopback(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host.lower() in _LOOPBACK_HOSTS


def build_email_router(service: Optional[EmailOutreachService] = None) -> APIRouter:
    """Build dedicated FastAPI APIRouter mounted at /api/email."""
    router = APIRouter()

    def _svc() -> EmailOutreachService:
        return service or get_email_service()

    def _require_auth(request: Request, strict_send: bool = False) -> None:
        """Protect email-sending and outreach management endpoints (never trusts tenant_id as auth)."""
        cfg = _svc().get_settings()
        token = _extract_token(request)

        if cfg.outreach_api_key:
            if not token or not hmac.compare_digest(token, cfg.outreach_api_key):
                raise HTTPException(
                    status_code=401,
                    detail="Unauthorized: provide a valid X-Outreach-API-Key or Bearer token.",
                )
            return

        if strict_send:
            if cfg.allow_local_unauth and _client_is_loopback(request):
                return
            raise HTTPException(
                status_code=401,
                detail=(
                    "Email sending endpoints are protected. Configure EMAIL_OUTREACH_API_KEY in .env "
                    "and pass X-Outreach-API-Key (or set EMAIL_OUTREACH_ALLOW_LOCAL_UNAUTH=true for loopback-only dev)."
                ),
            )

        if not _client_is_loopback(request) and not cfg.allow_local_unauth:
            raise HTTPException(
                status_code=403,
                detail="Remote access requires EMAIL_OUTREACH_API_KEY to be configured.",
            )

    def _auth_admin(request: Request) -> None:
        _require_auth(request, strict_send=False)

    def _auth_send(request: Request) -> None:
        _require_auth(request, strict_send=True)

    # ------------------------------------------------------------------
    # Configuration & Provider Connection Diagnostics
    # ------------------------------------------------------------------

    @router.get("/config", dependencies=[Depends(_auth_admin)])
    def get_email_config(tenant_id: str = "default"):
        svc = _svc()
        cfg = svc.get_settings()
        prov = svc.get_provider()
        summary = cfg.public_summary()
        summary["provider"] = prov.provider_name
        summary["configured"] = prov.is_configured()
        summary["sending_enabled"] = prov.is_configured()
        summary["worker"] = svc.worker.get_status()
        summary["sender_profiles_count"] = len(list_sender_profiles(tenant_id=tenant_id, db_path=svc.db_path))
        return summary

    @router.post("/test-connection", dependencies=[Depends(_auth_send)])
    def test_provider_connection(payload: Optional[TestConnectionRequest] = None):
        svc = _svc()
        prov = svc.get_provider()
        timeout = payload.timeout_seconds if payload else None
        res = prov.test_connection(timeout_seconds=timeout)
        return {
            "connected": res.connected,
            "configured": res.configured,
            "provider": res.provider,
            "message": res.message,
            "error": res.error,
        }

    # ------------------------------------------------------------------
    # Sender Business Profiles
    # ------------------------------------------------------------------

    @router.get("/sender-profiles", dependencies=[Depends(_auth_admin)])
    def get_sender_profiles(tenant_id: str = ""):
        return list_sender_profiles(tenant_id=tenant_id, db_path=_svc().db_path)

    @router.post("/sender-profiles", dependencies=[Depends(_auth_admin)])
    def create_or_update_sender_profile(payload: SenderProfileCreate):
        return save_sender_profile(payload.model_dump(), db_path=_svc().db_path)

    @router.put("/sender-profiles/{profile_id}", dependencies=[Depends(_auth_admin)])
    def update_sender_profile_route(profile_id: str, payload: SenderProfileUpdate):
        db = _svc().db_path
        existing = get_sender_profile(profile_id, db_path=db)
        if not existing:
            raise HTTPException(status_code=404, detail=f"Sender profile '{profile_id}' not found.")
        merged = {**existing, **{k: v for k, v in payload.model_dump().items() if v is not None}, "profile_id": profile_id}
        return save_sender_profile(merged, db_path=db)

    @router.delete("/sender-profiles/{profile_id}", dependencies=[Depends(_auth_admin)])
    def remove_sender_profile(profile_id: str):
        deleted = delete_sender_profile(profile_id, db_path=_svc().db_path)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Sender profile '{profile_id}' not found.")
        return {"deleted": True, "profile_id": profile_id}

    # ------------------------------------------------------------------
    # Lead Selection & Eligibility Assessment
    # ------------------------------------------------------------------

    @router.get("/leads/eligible", dependencies=[Depends(_auth_admin)])
    def get_eligible_leads(
        source_scrape_campaign_id: str = "",
        city: str = "",
        industry: str = "",
        company_size: str = "",
        min_lead_quality_score: int = Query(default=0, ge=0, le=100),
        min_cde_score: float = Query(default=0.0, ge=0.0, le=100.0),
        cde_tier: str = "",
        priority_band: str = "",
        min_unified_priority: float = Query(default=0.0, ge=0.0, le=100.0),
        require_cde: bool = False,
        require_email_evidence: bool = True,
        require_verified_lead: bool = True,
        include_ineligible: bool = True,
        tenant_id: str = "",
        limit: int = Query(default=100, ge=1, le=2000),
    ):
        svc = _svc()
        cfg = svc.get_settings()
        filters = {
            "source_scrape_campaign_id": source_scrape_campaign_id,
            "city": city,
            "industry": industry,
            "company_size": company_size,
            "min_lead_quality_score": min_lead_quality_score,
            "min_cde_score": min_cde_score,
            "allowed_cde_tiers": [t.strip() for t in cde_tier.split(",") if t.strip()],
            "allowed_priority_bands": [b.strip() for b in priority_band.split(",") if b.strip()],
            "min_unified_priority": min_unified_priority,
            "require_cde": require_cde,
            "require_email_evidence": require_email_evidence,
            "require_verified_lead": require_verified_lead,
            "exclude_not_qualified": True,
            "tenant_id": tenant_id,
            "limit": limit,
        }
        return query_leads_for_outreach(
            filters=filters,
            cooldown_days=cfg.cooldown_days,
            include_ineligible=include_ineligible,
            db_path=svc.db_path,
        )

    # ------------------------------------------------------------------
    # Email Campaigns & Generation
    # ------------------------------------------------------------------

    @router.post("/campaigns", dependencies=[Depends(_auth_admin)])
    def create_campaign_route(payload: EmailCampaignCreate):
        svc = _svc()
        try:
            return create_outreach_campaign(
                payload.model_dump(),
                settings=svc.get_settings(),
                db_path=svc.db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/campaigns", dependencies=[Depends(_auth_admin)])
    def list_campaigns_route(tenant_id: str = "", limit: int = Query(default=100, ge=1, le=500)):
        return list_email_campaigns(tenant_id=tenant_id, limit=limit, db_path=_svc().db_path)

    @router.get("/campaigns/{campaign_id}", dependencies=[Depends(_auth_admin)])
    def get_campaign_route(campaign_id: str):
        db = _svc().db_path
        camp = get_email_campaign(campaign_id, db_path=db)
        if not camp:
            raise HTTPException(status_code=404, detail=f"Email campaign '{campaign_id}' not found.")
        return {
            "campaign": camp,
            "analytics": get_campaign_analytics(campaign_id, db_path=db),
        }

    @router.post("/campaigns/{campaign_id}/generate", dependencies=[Depends(_auth_admin)])
    def generate_campaign_emails_route(campaign_id: str, payload: Optional[EmailGenerateRequest] = None):
        svc = _svc()
        req = payload or EmailGenerateRequest()
        try:
            return generate_emails_for_campaign(
                campaign_id,
                company_ids=req.company_ids or None,
                regenerate=req.regenerate,
                use_llm=req.use_llm,
                max_recipients=req.max_recipients,
                settings=svc.get_settings(),
                db_path=svc.db_path,
            )
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 422
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.get("/campaigns/{campaign_id}/messages", dependencies=[Depends(_auth_admin)])
    def list_campaign_messages_route(
        campaign_id: str,
        email_status: str = "",
        approval_status: str = "",
        limit: int = Query(default=500, ge=1, le=2000),
    ):
        db = _svc().db_path
        if not get_email_campaign(campaign_id, db_path=db):
            raise HTTPException(status_code=404, detail=f"Email campaign '{campaign_id}' not found.")
        return list_campaign_messages(
            campaign_id,
            email_status=email_status,
            approval_status=approval_status,
            limit=limit,
            db_path=db,
        )

    @router.get("/messages/{email_id}", dependencies=[Depends(_auth_admin)])
    def get_message_route(email_id: str):
        msg = get_email_message(email_id, db_path=_svc().db_path)
        if not msg:
            raise HTTPException(status_code=404, detail=f"Email message '{email_id}' not found.")
        return msg

    @router.put("/messages/{email_id}", dependencies=[Depends(_auth_admin)])
    def edit_message_route(email_id: str, payload: EmailMessageUpdate):
        try:
            return edit_email_message_content(
                email_id,
                subject=payload.subject,
                body_text=payload.body_text,
                db_path=_svc().db_path,
            )
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.post("/messages/{email_id}/regenerate", dependencies=[Depends(_auth_admin)])
    def regenerate_message_route(email_id: str, use_llm: Optional[bool] = None):
        svc = _svc()
        try:
            return regenerate_single_email(
                email_id,
                use_llm=use_llm,
                settings=svc.get_settings(),
                db_path=svc.db_path,
            )
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.post("/messages/{email_id}/approve", dependencies=[Depends(_auth_admin)])
    def approve_message_route(email_id: str, payload: Optional[EmailMessageApprovalRequest] = None):
        req = payload or EmailMessageApprovalRequest()
        try:
            return approve_or_reject_message(
                email_id,
                action=req.action,
                reason=req.reason,
                db_path=_svc().db_path,
            )
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.post("/campaigns/{campaign_id}/approve", dependencies=[Depends(_auth_admin)])
    def approve_campaign_route(campaign_id: str, payload: Optional[EmailCampaignApprovalRequest] = None):
        req = payload or EmailCampaignApprovalRequest()
        try:
            return approve_or_reject_campaign_emails(
                campaign_id,
                action=req.action,
                email_ids=req.email_ids or None,
                reason=req.reason,
                db_path=_svc().db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Sending, Queue Control & Campaign Lifecycle (Protected)
    # ------------------------------------------------------------------

    @router.post("/campaigns/{campaign_id}/send", dependencies=[Depends(_auth_send)])
    def send_campaign_route(campaign_id: str, payload: Optional[EmailCampaignSendRequest] = None):
        svc = _svc()
        req = payload or EmailCampaignSendRequest()
        try:
            return svc.start_campaign_sending(
                campaign_id,
                email_ids=req.email_ids or None,
                process_async=req.process_async,
            )
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/campaigns/{campaign_id}/pause", dependencies=[Depends(_auth_send)])
    def pause_campaign_route(campaign_id: str):
        try:
            return _svc().pause_campaign(campaign_id)
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.post("/campaigns/{campaign_id}/resume", dependencies=[Depends(_auth_send)])
    def resume_campaign_route(campaign_id: str):
        try:
            return _svc().resume_campaign(campaign_id)
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.post("/campaigns/{campaign_id}/cancel", dependencies=[Depends(_auth_send)])
    def cancel_campaign_route(campaign_id: str):
        try:
            return _svc().cancel_campaign(campaign_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/worker/status", dependencies=[Depends(_auth_admin)])
    def get_worker_status_route():
        return _svc().worker.get_status()

    @router.post("/worker/process", dependencies=[Depends(_auth_send)])
    def process_queue_once_route(max_messages: int = Query(default=25, ge=1, le=200)):
        svc = _svc()
        prov = svc.get_provider()
        if not prov.is_configured():
            raise HTTPException(status_code=400, detail="Email provider is not configured.")
        results = svc.worker.process_pending_once(max_messages=max_messages, provider=prov)
        return {"processed_count": len(results), "results": results}

    # ------------------------------------------------------------------
    # Analytics, Logs & CSV Export
    # ------------------------------------------------------------------

    @router.get("/campaigns/{campaign_id}/analytics", dependencies=[Depends(_auth_admin)])
    def campaign_analytics_route(campaign_id: str):
        analytics = get_campaign_analytics(campaign_id, db_path=_svc().db_path)
        if not analytics:
            raise HTTPException(status_code=404, detail=f"Email campaign '{campaign_id}' not found.")
        return analytics

    @router.get("/campaigns/{campaign_id}/export", dependencies=[Depends(_auth_admin)])
    def export_campaign_csv_route(campaign_id: str):
        db = _svc().db_path
        if not get_email_campaign(campaign_id, db_path=db):
            raise HTTPException(status_code=404, detail=f"Email campaign '{campaign_id}' not found.")
        csv_text = export_campaign_results_csv(campaign_id, db_path=db)
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="email_campaign_{campaign_id}.csv"'},
        )

    @router.get("/logs", dependencies=[Depends(_auth_admin)])
    def get_email_logs_route(
        campaign_id: str = "",
        email_id: str = "",
        event_type: str = "",
        limit: int = Query(default=100, ge=1, le=1000),
    ):
        return list_email_events(
            campaign_id=campaign_id,
            email_id=email_id,
            event_type=event_type,
            limit=limit,
            db_path=_svc().db_path,
        )

    # ------------------------------------------------------------------
    # Suppressions & Public Recipient Unsubscribe (Opt-Out)
    # ------------------------------------------------------------------

    @router.get("/suppressions", dependencies=[Depends(_auth_admin)])
    def list_suppressions_route(limit: int = Query(default=200, ge=1, le=2000)):
        return list_suppressions(limit=limit, db_path=_svc().db_path)

    @router.post("/suppressions", dependencies=[Depends(_auth_admin)])
    def add_suppression_route(payload: SuppressionCreateRequest):
        try:
            return add_suppression(
                email_address=payload.email_address,
                reason=payload.reason,
                source=payload.source,
                company_id=payload.company_id,
                campaign_id=payload.campaign_id,
                notes=payload.notes,
                db_path=_svc().db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/suppressions/{email_address}", dependencies=[Depends(_auth_admin)])
    def remove_suppression_route(email_address: str):
        removed = remove_suppression(email_address, db_path=_svc().db_path)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Email '{email_address}' not found in suppression list.")
        return {"deleted": True, "email_address": email_address.lower()}

    @router.get("/unsubscribe/{token}")
    def unsubscribe_get_route(token: str, request: Request, format: str = ""):
        res = process_unsubscribe_token(token, source="unsubscribe_link_get", db_path=_svc().db_path)
        if not res:
            raise HTTPException(status_code=404, detail="Invalid or unknown unsubscribe token.")
        accept = (request.headers.get("accept") or "").lower()
        if format == "json" or ("application/json" in accept and "text/html" not in accept):
            return JSONResponse(res)
        safe_email = html.escape(res["email_address"])
        safe_co = html.escape(res.get("company_name") or "")
        body = (
            "<!doctype html><html><head><meta charset='utf-8'/><title>Unsubscribed</title></head>"
            "<body style='font-family:sans-serif;max-width:520px;margin:60px auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;'>"
            "<h2 style='margin-top:0;color:#0f172a;'>You have been unsubscribed</h2>"
            f"<p style='color:#334155;'><strong>{safe_email}</strong>"
            + (f" ({safe_co})" if safe_co else "")
            + " has been permanently added to our suppression list and will not receive further outreach or follow-up emails.</p>"
            "</body></html>"
        )
        return HTMLResponse(content=body, status_code=200)

    @router.post("/unsubscribe/{token}")
    def unsubscribe_post_route(token: str):
        res = process_unsubscribe_token(token, source="one_click_post", db_path=_svc().db_path)
        if not res:
            raise HTTPException(status_code=404, detail="Invalid or unknown unsubscribe token.")
        return res

    # ------------------------------------------------------------------
    # Follow-up Management & Post-Scrape Automation Rules
    # ------------------------------------------------------------------

    @router.get("/followups", dependencies=[Depends(_auth_admin)])
    def list_followups_route(campaign_id: str = "", status: str = "", limit: int = Query(default=200, ge=1, le=1000)):
        return list_followups(campaign_id=campaign_id, status=status, limit=limit, db_path=_svc().db_path)

    @router.post("/campaigns/{campaign_id}/followups/schedule", dependencies=[Depends(_auth_admin)])
    def schedule_followups_route(campaign_id: str, payload: Optional[FollowupScheduleRequest] = None):
        req = payload or FollowupScheduleRequest()
        try:
            return schedule_followups_for_campaign(
                campaign_id,
                email_ids=req.email_ids or None,
                delay_days=req.delay_days,
                step_number=req.step_number,
                template_name=req.template_name,
                db_path=_svc().db_path,
            )
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.post("/followups/{followup_id}/prepare", dependencies=[Depends(_auth_admin)])
    def prepare_followup_draft_route(followup_id: str):
        try:
            return prepare_followup_draft(followup_id, db_path=_svc().db_path)
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 409
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.post("/followups/{followup_id}/reply-detected", dependencies=[Depends(_auth_admin)])
    def followup_reply_detected_route(followup_id: str, payload: Optional[FollowupReplyDetectedRequest] = None):
        req = payload or FollowupReplyDetectedRequest()
        try:
            return mark_reply_detected(
                followup_id=followup_id,
                detection_source=req.detection_source,
                notes=req.notes,
                db_path=_svc().db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/followups/{followup_id}/cancel", dependencies=[Depends(_auth_admin)])
    def cancel_followup_route(followup_id: str, reason: str = "Cancelled by operator"):
        try:
            return cancel_followup(followup_id, reason=reason, db_path=_svc().db_path)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/automations", dependencies=[Depends(_auth_admin)])
    def list_automations_route(tenant_id: str = ""):
        return list_automation_rules(tenant_id=tenant_id, db_path=_svc().db_path)

    @router.post("/automations", dependencies=[Depends(_auth_admin)])
    def save_automation_route(payload: AutomationRuleCreate):
        db = _svc().db_path
        if not get_sender_profile(payload.sender_profile_id, db_path=db):
            raise HTTPException(status_code=404, detail=f"Sender profile '{payload.sender_profile_id}' not found.")
        return save_automation_rule(payload.model_dump(), db_path=db)

    return router
