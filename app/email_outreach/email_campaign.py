"""Email Campaign Management, Approval Workflows, and Post-Scrape Automation."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.cde.llm import LLMProvider
from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, init_db

from .config import EmailOutreachSettings, get_email_settings
from .email_generator import generate_personalized_email
from .email_provider import BaseEmailProvider
from .email_queue import enqueue_approved_messages
from .email_suppression import is_email_suppressed
from .email_tracking import record_email_event
from .email_validation import query_leads_for_outreach
from .persistence import (
    create_email_campaign,
    get_default_sender_profile,
    get_email_campaign,
    get_email_message,
    get_sender_profile,
    list_automation_rules,
    list_campaign_messages,
    sync_campaign_counters,
    update_email_campaign,
    update_email_message,
    upsert_email_message,
)
from .personalization import build_personalization_context, validate_sender_profile


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_sender_for_campaign(
    sender_profile_id: str = "",
    inline_sender: Optional[dict[str, Any]] = None,
    tenant_id: str = "default",
    db_path: str = DATABASE_PATH,
) -> tuple[str, dict[str, Any]]:
    if inline_sender:
        validate_sender_profile(inline_sender)
        return str(inline_sender.get("profile_id") or ""), dict(inline_sender)
    if sender_profile_id:
        prof = get_sender_profile(sender_profile_id, db_path=db_path)
        if not prof:
            raise ValueError(f"Sender profile '{sender_profile_id}' not found.")
        validate_sender_profile(prof)
        return prof["profile_id"], prof
    default_prof = get_default_sender_profile(tenant_id=tenant_id, db_path=db_path)
    if not default_prof:
        raise ValueError(
            "No sender profile configured. Create a sender business profile before creating or generating an email campaign."
        )
    validate_sender_profile(default_prof)
    return default_prof["profile_id"], default_prof


def create_outreach_campaign(
    payload: dict[str, Any],
    *,
    settings: Optional[EmailOutreachSettings] = None,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Create an email outreach campaign backed by existing Dakini `companies` leads."""
    cfg = settings or get_email_settings(db_path=db_path)
    target_db = db_path or cfg.db_path
    init_db(target_db)
    tenant_id = (payload.get("tenant_id") or "default").strip() or "default"

    sp_id, sp_dict = _resolve_sender_for_campaign(
        sender_profile_id=str(payload.get("sender_profile_id") or ""),
        inline_sender=payload.get("sender_profile"),
        tenant_id=tenant_id,
        db_path=target_db,
    )

    filters = dict(payload.get("qualification_filters") or {})
    if payload.get("source_scrape_campaign_id") and not filters.get("source_scrape_campaign_id"):
        filters["source_scrape_campaign_id"] = payload["source_scrape_campaign_id"]
    if payload.get("target_city") and not filters.get("city"):
        filters["city"] = payload["target_city"]
    if payload.get("target_industry") and not filters.get("industry"):
        filters["industry"] = payload["target_industry"]
    if tenant_id and not filters.get("tenant_id"):
        filters["tenant_id"] = tenant_id

    selected_ids = [str(cid).strip() for cid in (payload.get("selected_company_ids") or []) if str(cid).strip()]
    max_rec = int(payload.get("max_recipients") or 50)
    filters["limit"] = max(int(filters.get("limit") or max_rec), max_rec)

    assessment = query_leads_for_outreach(
        filters=filters,
        company_ids=selected_ids or None,
        cooldown_days=cfg.cooldown_days,
        db_path=target_db,
    )

    camp_record = create_email_campaign(
        {
            "campaign_name": payload["campaign_name"],
            "objective": payload.get("objective", ""),
            "source_scrape_campaign_id": payload.get("source_scrape_campaign_id", ""),
            "sender_profile_id": sp_id,
            "sender_profile": sp_dict,
            "target_industry": payload.get("target_industry", ""),
            "target_city": payload.get("target_city", ""),
            "selected_company_ids": selected_ids,
            "qualification_filters": filters,
            "promoted_offering": payload.get("promoted_offering") or sp_dict.get("products_services", ""),
            "value_proposition": payload.get("value_proposition") or sp_dict.get("value_proposition", ""),
            "email_tone": payload.get("email_tone") or sp_dict.get("preferred_tone", "professional"),
            "call_to_action": payload.get("call_to_action", ""),
            "max_recipients": max_rec,
            "daily_sending_limit": int(payload.get("daily_sending_limit") or cfg.daily_limit),
            "generation_settings": payload.get("generation_settings") or {},
            "approval_mode": payload.get("approval_mode") or "manual",
            "auto_send_enabled": bool(payload.get("auto_send_enabled", False)),
            "status": "draft",
            "total_selected_leads": assessment["total_scanned"],
            "total_eligible_leads": assessment["eligible_count"],
            "tenant_id": tenant_id,
        },
        db_path=target_db,
    )

    record_email_event(
        "campaign_created",
        campaign_id=camp_record["campaign_id"],
        details={
            "campaign_name": camp_record["campaign_name"],
            "source_scrape_campaign_id": camp_record["source_scrape_campaign_id"],
            "total_selected": assessment["total_scanned"],
            "total_eligible": assessment["eligible_count"],
            "approval_mode": camp_record["approval_mode"],
            "auto_send_enabled": camp_record["auto_send_enabled"],
        },
        db_path=target_db,
    )
    return {
        "campaign": camp_record,
        "eligibility_summary": {
            "total_scanned": assessment["total_scanned"],
            "eligible_count": assessment["eligible_count"],
            "ineligible_count": assessment["ineligible_count"],
            "ineligible_leads": assessment["ineligible_leads"],
        },
    }


def generate_emails_for_campaign(
    campaign_id: str,
    *,
    company_ids: Optional[list[str]] = None,
    regenerate: bool = False,
    use_llm: Optional[bool] = None,
    max_recipients: Optional[int] = None,
    llm: Optional[LLMProvider] = None,
    settings: Optional[EmailOutreachSettings] = None,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Generate individualized email drafts for eligible leads in an email campaign."""
    cfg = settings or get_email_settings(db_path=db_path)
    target_db = db_path or cfg.db_path
    camp = get_email_campaign(campaign_id, db_path=target_db)
    if not camp:
        raise ValueError(f"Email campaign '{campaign_id}' not found.")
    if camp["status"] == "cancelled":
        raise ValueError("Cannot generate emails for a cancelled campaign.")

    sender_profile = camp.get("sender_profile") or {}
    if not sender_profile and camp.get("sender_profile_id"):
        sender_profile = get_sender_profile(camp["sender_profile_id"], db_path=target_db) or {}
    validate_sender_profile(sender_profile)

    filters = dict(camp.get("qualification_filters") or {})
    if camp.get("source_scrape_campaign_id") and not filters.get("source_scrape_campaign_id"):
        filters["source_scrape_campaign_id"] = camp["source_scrape_campaign_id"]
    if camp.get("target_city") and not filters.get("city"):
        filters["city"] = camp["target_city"]
    if camp.get("target_industry") and not filters.get("industry"):
        filters["industry"] = camp["target_industry"]
    if camp.get("tenant_id"):
        filters["tenant_id"] = camp["tenant_id"]

    eff_max = int(max_recipients or camp.get("max_recipients") or 50)
    filters["limit"] = max(int(filters.get("limit") or eff_max), eff_max)
    target_cids = company_ids or camp.get("selected_company_ids") or None

    # Allow regeneration within same campaign by temporarily ignoring in-campaign draft check when regenerate=True
    assessment = query_leads_for_outreach(
        filters=filters,
        company_ids=target_cids,
        email_campaign_id="" if regenerate else campaign_id,
        cooldown_days=cfg.cooldown_days,
        db_path=target_db,
    )

    gen_settings = dict(camp.get("generation_settings") or {})
    eff_use_llm = use_llm if use_llm is not None else gen_settings.get("use_llm")
    include_unsub = bool(gen_settings.get("include_unsubscribe", True))
    auto_approve = camp.get("approval_mode") == "automatic"

    update_email_campaign(
        campaign_id,
        db_path=target_db,
        status="generating",
        total_selected_leads=assessment["total_scanned"],
        total_eligible_leads=assessment["eligible_count"],
    )

    generated: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    existing_by_cid = {
        m["company_id"]: m
        for m in list_campaign_messages(campaign_id, limit=2000, db_path=target_db)
    }

    for lead in assessment["eligible_leads"][:eff_max]:
        cid = lead["company_id"]
        existing_msg = existing_by_cid.get(cid)
        if existing_msg and not regenerate:
            continue
        if existing_msg and existing_msg["email_status"] in ("sent", "sending", "queued", "ambiguous"):
            continue

        unsub_token = existing_msg["unsubscribe_token"] if existing_msg else uuid.uuid4().hex
        unsub_url = f"{cfg.public_base_url}/api/email/unsubscribe/{unsub_token}"

        try:
            ctx = build_personalization_context(
                company_id=cid,
                sender_profile=sender_profile,
                campaign_config=camp,
                db_path=target_db,
            )
            draft = generate_personalized_email(
                ctx,
                unsubscribe_url=unsub_url,
                include_unsubscribe=include_unsub,
                use_llm=eff_use_llm,
                llm=llm,
                settings=cfg,
            )
            saved_msg = upsert_email_message(
                {
                    "email_id": existing_msg["email_id"] if existing_msg else None,
                    "campaign_id": campaign_id,
                    "company_id": cid,
                    "recipient_email": lead["email"],
                    "recipient_name": draft["recipient_name"],
                    "recipient_role": draft["recipient_role"],
                    "recipient_company": draft["recipient_company"],
                    "subject": draft["subject"],
                    "body_text": draft["body_text"],
                    "body_html": draft["body_html"],
                    "personalization_context": draft["personalization_context"],
                    "evidence_references": draft["evidence_references"],
                    "cde_run_id": draft["cde_run_id"],
                    "email_status": "approved" if auto_approve else "draft",
                    "approval_status": "approved" if auto_approve else "pending",
                    "unsubscribe_token": unsub_token,
                    "max_retries": cfg.max_retries,
                },
                db_path=target_db,
            )
            generated.append(saved_msg)
            record_email_event(
                "email_generated",
                campaign_id=campaign_id,
                email_id=saved_msg["email_id"],
                company_id=cid,
                recipient_email=lead["email"],
                details={
                    "generation_mode": draft["personalization_context"].get("generation_mode"),
                    "cde_available": draft["personalization_context"].get("cde_available"),
                    "approval_status": saved_msg["approval_status"],
                },
                db_path=target_db,
            )
        except Exception as exc:
            errors.append({"company_id": cid, "error": str(exc)})

    updated_camp = sync_campaign_counters(campaign_id, db_path=target_db) or camp
    final_status = "ready_for_review" if (updated_camp.get("total_generated_emails", 0) > 0) else "draft"
    if updated_camp.get("status") not in ("queued", "sending", "completed", "paused", "cancelled"):
        updated_camp = update_email_campaign(campaign_id, db_path=target_db, status=final_status) or updated_camp

    return {
        "campaign": updated_camp,
        "generated_count": len(generated),
        "messages": generated,
        "eligible_count": assessment["eligible_count"],
        "ineligible_count": assessment["ineligible_count"],
        "ineligible_leads": assessment["ineligible_leads"],
        "errors": errors,
    }


def edit_email_message_content(
    email_id: str,
    *,
    subject: Optional[str] = None,
    body_text: Optional[str] = None,
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Edit subject or body of an unsent generated email draft."""
    msg = get_email_message(email_id, db_path=db_path)
    if not msg:
        raise ValueError(f"Email message '{email_id}' not found.")
    if msg["email_status"] in ("sent", "sending", "queued", "ambiguous"):
        raise ValueError(f"Cannot edit email in status '{msg['email_status']}'.")

    updates: dict[str, Any] = {}
    if subject is not None:
        updates["subject"] = subject.strip()
    if body_text is not None:
        updates["body_text"] = body_text.strip()
        import html as _html
        updates["body_html"] = (
            "<div style='font-family:sans-serif;font-size:14px;line-height:1.6;color:#0f172a;'>"
            + "".join(f"<p>{_html.escape(p)}</p>" for p in body_text.strip().split("\n\n") if p.strip())
            + "</div>"
        )
    if msg["approval_status"] == "rejected":
        updates["approval_status"] = "pending"
        updates["email_status"] = "draft"

    ctx = dict(msg.get("personalization_context") or {})
    ctx["operator_edited"] = True
    ctx["edited_at"] = _now_iso()
    updates["personalization_context"] = ctx

    updated = update_email_message(email_id, db_path=db_path, **updates) or msg
    record_email_event(
        "email_edited",
        campaign_id=updated["campaign_id"],
        email_id=email_id,
        company_id=updated["company_id"],
        recipient_email=updated["recipient_email"],
        details={"subject_updated": subject is not None, "body_updated": body_text is not None},
        db_path=db_path,
    )
    return updated


def regenerate_single_email(
    email_id: str,
    *,
    use_llm: Optional[bool] = None,
    llm: Optional[LLMProvider] = None,
    settings: Optional[EmailOutreachSettings] = None,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Regenerate a single unsent email message using latest scraper + CDE context."""
    cfg = settings or get_email_settings(db_path=db_path)
    target_db = db_path or cfg.db_path
    msg = get_email_message(email_id, db_path=target_db)
    if not msg:
        raise ValueError(f"Email message '{email_id}' not found.")
    if msg["email_status"] in ("sent", "sending", "queued", "ambiguous"):
        raise ValueError(f"Cannot regenerate email in status '{msg['email_status']}'.")

    camp = get_email_campaign(msg["campaign_id"], db_path=target_db)
    if not camp:
        raise ValueError("Parent campaign not found.")
    sender_profile = camp.get("sender_profile") or get_sender_profile(camp.get("sender_profile_id", ""), db_path=target_db) or {}
    unsub_url = f"{cfg.public_base_url}/api/email/unsubscribe/{msg['unsubscribe_token']}"
    ctx = build_personalization_context(
        company_id=msg["company_id"],
        sender_profile=sender_profile,
        campaign_config=camp,
        db_path=target_db,
    )
    draft = generate_personalized_email(
        ctx,
        unsubscribe_url=unsub_url,
        use_llm=use_llm,
        llm=llm,
        settings=cfg,
    )
    updated = update_email_message(
        email_id,
        db_path=target_db,
        subject=draft["subject"],
        body_text=draft["body_text"],
        body_html=draft["body_html"],
        recipient_name=draft["recipient_name"],
        recipient_role=draft["recipient_role"],
        cde_run_id=draft["cde_run_id"],
        personalization_context=draft["personalization_context"],
        evidence_references=draft["evidence_references"],
        approval_status="pending",
        email_status="draft",
    ) or msg
    record_email_event(
        "email_regenerated",
        campaign_id=updated["campaign_id"],
        email_id=email_id,
        company_id=updated["company_id"],
        recipient_email=updated["recipient_email"],
        db_path=target_db,
    )
    return updated


def approve_or_reject_message(
    email_id: str,
    action: str = "approve",
    reason: str = "",
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Approve or reject an individual email draft."""
    msg = get_email_message(email_id, db_path=db_path)
    if not msg:
        raise ValueError(f"Email message '{email_id}' not found.")
    if msg["email_status"] in ("sent", "sending", "ambiguous"):
        raise ValueError(f"Cannot modify approval for email in status '{msg['email_status']}'.")
    if action == "approve" and is_email_suppressed(msg["recipient_email"], db_path=db_path):
        update_email_message(email_id, db_path=db_path, email_status="suppressed", last_error="Suppressed recipient")
        raise ValueError(f"Recipient '{msg['recipient_email']}' is permanently suppressed.")

    if action == "approve":
        updated = update_email_message(
            email_id,
            db_path=db_path,
            approval_status="approved",
            email_status="approved" if msg["email_status"] in ("draft", "rejected") else msg["email_status"],
        )
        record_email_event(
            "email_approved",
            campaign_id=msg["campaign_id"],
            email_id=email_id,
            company_id=msg["company_id"],
            recipient_email=msg["recipient_email"],
            db_path=db_path,
        )
    else:
        updated = update_email_message(
            email_id,
            db_path=db_path,
            approval_status="rejected",
            email_status="rejected",
            last_error=reason or "Rejected during review",
        )
        record_email_event(
            "email_rejected",
            campaign_id=msg["campaign_id"],
            email_id=email_id,
            company_id=msg["company_id"],
            recipient_email=msg["recipient_email"],
            details={"reason": reason},
            db_path=db_path,
        )
    return updated or msg


def approve_or_reject_campaign_emails(
    campaign_id: str,
    *,
    action: str = "approve",
    email_ids: Optional[list[str]] = None,
    reason: str = "",
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Approve or reject all eligible (or selected) messages in a campaign."""
    camp = get_email_campaign(campaign_id, db_path=db_path)
    if not camp:
        raise ValueError(f"Email campaign '{campaign_id}' not found.")

    messages = list_campaign_messages(campaign_id, limit=2000, db_path=db_path)
    target_set = set(email_ids) if email_ids else None
    updated_ids: list[str] = []
    skipped: list[dict[str, str]] = []

    for m in messages:
        if target_set is not None and m["email_id"] not in target_set:
            continue
        if m["email_status"] in ("sent", "sending", "ambiguous", "suppressed", "cancelled"):
            skipped.append({"email_id": m["email_id"], "reason": m["email_status"]})
            continue
        try:
            approve_or_reject_message(m["email_id"], action=action, reason=reason, db_path=db_path)
            updated_ids.append(m["email_id"])
        except Exception as exc:
            skipped.append({"email_id": m["email_id"], "reason": str(exc)})

    return {
        "campaign": get_email_campaign(campaign_id, db_path=db_path),
        "updated_count": len(updated_ids),
        "updated_email_ids": updated_ids,
        "skipped": skipped,
    }


def pause_email_campaign(campaign_id: str, db_path: str = DATABASE_PATH) -> dict[str, Any]:
    camp = get_email_campaign(campaign_id, db_path=db_path)
    if not camp:
        raise ValueError(f"Email campaign '{campaign_id}' not found.")
    if camp["status"] in ("cancelled", "completed"):
        raise ValueError(f"Cannot pause campaign in status '{camp['status']}'.")
    updated = update_email_campaign(campaign_id, db_path=db_path, status="paused") or camp
    record_email_event("campaign_paused", campaign_id=campaign_id, db_path=db_path)
    return updated


def resume_email_campaign(campaign_id: str, db_path: str = DATABASE_PATH) -> dict[str, Any]:
    camp = get_email_campaign(campaign_id, db_path=db_path)
    if not camp:
        raise ValueError(f"Email campaign '{campaign_id}' not found.")
    if camp["status"] != "paused":
        raise ValueError(f"Campaign is '{camp['status']}', not 'paused'.")
    msgs = list_campaign_messages(campaign_id, limit=2000, db_path=db_path)
    has_queued = any(m["email_status"] in ("queued", "retry_scheduled") for m in msgs)
    new_status = "queued" if has_queued else ("ready_for_review" if msgs else "draft")
    updated = update_email_campaign(campaign_id, db_path=db_path, status=new_status) or camp
    record_email_event("campaign_resumed", campaign_id=campaign_id, details={"new_status": new_status}, db_path=db_path)
    return updated


def cancel_email_campaign(campaign_id: str, db_path: str = DATABASE_PATH) -> dict[str, Any]:
    camp = get_email_campaign(campaign_id, db_path=db_path)
    if not camp:
        raise ValueError(f"Email campaign '{campaign_id}' not found.")
    now = _now_iso()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE email_messages
                    SET email_status = 'cancelled',
                        last_error = 'Campaign cancelled by operator',
                        updated_at = ?
                    WHERE campaign_id = ?
                      AND email_status IN ('draft', 'approved', 'queued', 'retry_scheduled')
                    """,
                    (now, campaign_id),
                )
                conn.execute(
                    """
                    UPDATE email_followups
                    SET status = 'cancelled_manual',
                        cancellation_reason = 'Parent campaign cancelled',
                        updated_at = ?
                    WHERE campaign_id = ?
                      AND status IN ('scheduled', 'paused', 'ready_for_review')
                    """,
                    (now, campaign_id),
                )
                conn.execute(
                    "UPDATE email_campaigns SET status = 'cancelled', completed_at = ?, updated_at = ? WHERE campaign_id = ?",
                    (now, now, campaign_id),
                )
        finally:
            conn.close()
    sync_campaign_counters(campaign_id, db_path=db_path)
    record_email_event("campaign_cancelled", campaign_id=campaign_id, db_path=db_path)
    return get_email_campaign(campaign_id, db_path=db_path) or camp


# =========================================================================
# Automatic Mode: Post-Scrape Campaign Completion Hook
# =========================================================================

def _claim_automation_execution(scrape_campaign_id: str, rule_id: str, db_path: str) -> bool:
    """Idempotency lock ensuring one scrape campaign only triggers each rule once."""
    now = _now_iso()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO email_automation_executions (
                        scrape_campaign_id, rule_id, email_campaign_id, status, created_at
                    ) VALUES (?, ?, '', 'started', ?)
                    """,
                    (scrape_campaign_id, rule_id, now),
                )
                return cur.rowcount > 0
        finally:
            conn.close()


def _finalize_automation_execution(scrape_campaign_id: str, rule_id: str, email_campaign_id: str, status: str, db_path: str) -> None:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE email_automation_executions
                    SET email_campaign_id = ?, status = ?
                    WHERE scrape_campaign_id = ? AND rule_id = ?
                    """,
                    (email_campaign_id, status, scrape_campaign_id, rule_id),
                )
        finally:
            conn.close()


def process_scrape_campaign_completion(
    scrape_campaign_id: str,
    city: str = "",
    category: str = "",
    tenant_id: str = "default",
    was_cancelled: bool = False,
    provider: Optional[BaseEmailProvider] = None,
    llm: Optional[LLMProvider] = None,
    settings: Optional[EmailOutreachSettings] = None,
    wake_worker_fn: Optional[Any] = None,
    db_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Evaluate enabled automation rules when a scraping campaign completes and generate drafts."""
    if not scrape_campaign_id or was_cancelled:
        return []
    cfg = settings or get_email_settings(db_path=db_path)
    target_db = db_path or cfg.db_path
    rules = list_automation_rules(enabled_only=True, tenant_id=tenant_id, db_path=target_db)
    if not rules:
        return []

    results: list[dict[str, Any]] = []
    clean_city = (city or "").strip().lower()
    clean_cat = (category or "").strip().lower()

    for rule in rules:
        r_city = (rule.get("target_city") or "*").strip().lower()
        r_ind = (rule.get("target_industry") or "*").strip().lower()
        if r_city not in ("*", "all", "") and clean_city and r_city != clean_city:
            continue
        if r_ind not in ("*", "all", "") and clean_cat and r_ind not in clean_cat and clean_cat not in r_ind:
            continue

        if not _claim_automation_execution(scrape_campaign_id, rule["rule_id"], target_db):
            # Duplicate campaign completion protection
            continue

        try:
            q_filters = dict(rule.get("qualification_filters") or {})
            q_filters["source_scrape_campaign_id"] = scrape_campaign_id
            if city and not q_filters.get("city"):
                q_filters["city"] = city
            if category and not q_filters.get("industry"):
                q_filters["industry"] = category
            q_filters["tenant_id"] = tenant_id

            created = create_outreach_campaign(
                {
                    "campaign_name": f"{rule['rule_name']} ({city or 'Auto'} - {scrape_campaign_id})",
                    "objective": f"Automated outreach from completed discovery campaign {scrape_campaign_id}",
                    "source_scrape_campaign_id": scrape_campaign_id,
                    "sender_profile_id": rule["sender_profile_id"],
                    "target_city": city,
                    "target_industry": category,
                    "qualification_filters": q_filters,
                    "promoted_offering": rule.get("promoted_offering", ""),
                    "value_proposition": rule.get("value_proposition", ""),
                    "email_tone": rule.get("email_tone", "professional"),
                    "call_to_action": rule.get("call_to_action", ""),
                    "max_recipients": rule.get("max_recipients", 25),
                    "daily_sending_limit": rule.get("daily_sending_limit", 25),
                    "approval_mode": rule.get("approval_mode", "manual"),
                    "auto_send_enabled": rule.get("auto_send_enabled", False),
                    "tenant_id": tenant_id,
                },
                settings=cfg,
                db_path=target_db,
            )
            ecamp_id = created["campaign"]["campaign_id"]
            gen_res = generate_emails_for_campaign(
                ecamp_id,
                llm=llm,
                settings=cfg,
                db_path=target_db,
            )

            queued_count = 0
            # Never auto-send unless BOTH approval_mode=='automatic' AND auto_send_enabled==True AND provider configured
            prov_ready = provider.is_configured() if provider is not None else cfg.sending_enabled
            if rule.get("approval_mode") == "automatic" and rule.get("auto_send_enabled") and prov_ready and gen_res["generated_count"] > 0:
                q_res = enqueue_approved_messages(ecamp_id, db_path=target_db)
                queued_count = q_res["queued_count"]
                if queued_count > 0 and wake_worker_fn is not None:
                    wake_worker_fn()

            _finalize_automation_execution(scrape_campaign_id, rule["rule_id"], ecamp_id, "completed", target_db)
            results.append({
                "rule_id": rule["rule_id"],
                "email_campaign_id": ecamp_id,
                "generated_count": gen_res["generated_count"],
                "queued_count": queued_count,
            })
        except Exception as exc:
            _finalize_automation_execution(scrape_campaign_id, rule["rule_id"], "", f"failed:{exc}", target_db)
            record_email_event(
                "automation_rule_failed",
                details={"scrape_campaign_id": scrape_campaign_id, "rule_id": rule["rule_id"], "error": str(exc)},
                db_path=target_db,
            )

    return results


def schedule_scrape_completion_hook(
    scrape_campaign_id: str,
    city: str = "",
    category: str = "",
    tenant_id: str = "default",
    was_cancelled: bool = False,
    db_path: str = DATABASE_PATH,
) -> None:
    """Run post-scrape email automation asynchronously so scraping HTTP responses never block."""
    if not scrape_campaign_id or was_cancelled:
        return

    def _bg() -> None:
        try:
            from .email_service import get_email_service
            svc = get_email_service(db_path=db_path)
            process_scrape_campaign_completion(
                scrape_campaign_id=scrape_campaign_id,
                city=city,
                category=category,
                tenant_id=tenant_id,
                was_cancelled=was_cancelled,
                provider=svc.get_provider(),
                settings=svc.get_settings(),
                wake_worker_fn=svc.ensure_worker_running_and_wake,
                db_path=db_path,
            )
        except Exception:
            pass

    t = threading.Thread(target=_bg, name=f"EmailAuto-{scrape_campaign_id[:12]}", daemon=True)
    t.start()
