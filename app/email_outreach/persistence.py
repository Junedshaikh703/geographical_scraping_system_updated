"""SQLite WAL-safe persistence layer for Email Outreach."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, init_db


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_loads(raw: Any, default: Any) -> Any:
    if isinstance(raw, type(default)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except Exception:
            return default
    return default


def _hydrate_campaign(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["sender_profile"] = _json_loads(d.pop("sender_profile_json", "{}"), {})
    d["selected_company_ids"] = _json_loads(d.pop("selected_company_ids_json", "[]"), [])
    d["qualification_filters"] = _json_loads(d.pop("qualification_filters_json", "{}"), {})
    d["generation_settings"] = _json_loads(d.pop("generation_settings_json", "{}"), {})
    d["auto_send_enabled"] = bool(d.get("auto_send_enabled", 0))
    return d


def _hydrate_message(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["personalization_context"] = _json_loads(d.pop("personalization_context_json", "{}"), {})
    d["evidence_references"] = _json_loads(d.pop("evidence_references_json", "[]"), [])
    d["is_followup"] = bool(d.get("is_followup", 0))
    return d


# =========================================================================
# Sender Profiles
# =========================================================================

def save_sender_profile(data: dict[str, Any], db_path: str = DATABASE_PATH) -> dict[str, Any]:
    """Create or update a sender business profile (never stores SMTP secrets)."""
    init_db(db_path)
    now = _now_iso()
    profile_id = (data.get("profile_id") or "").strip() or f"sp_{uuid.uuid4().hex[:12]}"
    tenant_id = (data.get("tenant_id") or "default").strip() or "default"
    is_default = 1 if data.get("is_default") else 0

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                if is_default:
                    conn.execute(
                        "UPDATE email_sender_profiles SET is_default = 0 WHERE COALESCE(tenant_id, 'default') = ?",
                        (tenant_id,),
                    )
                conn.execute(
                    """
                    INSERT INTO email_sender_profiles (
                        profile_id, profile_name, sender_name, sender_email, company_name,
                        company_website, designation, company_description, products_services,
                        usp, target_customer_profile, value_proposition, preferred_tone,
                        default_signature, is_default, tenant_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(profile_id) DO UPDATE SET
                        profile_name = excluded.profile_name,
                        sender_name = excluded.sender_name,
                        sender_email = excluded.sender_email,
                        company_name = excluded.company_name,
                        company_website = excluded.company_website,
                        designation = excluded.designation,
                        company_description = excluded.company_description,
                        products_services = excluded.products_services,
                        usp = excluded.usp,
                        target_customer_profile = excluded.target_customer_profile,
                        value_proposition = excluded.value_proposition,
                        preferred_tone = excluded.preferred_tone,
                        default_signature = excluded.default_signature,
                        is_default = excluded.is_default,
                        tenant_id = excluded.tenant_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        profile_id,
                        (data.get("profile_name") or "").strip(),
                        (data.get("sender_name") or "").strip(),
                        (data.get("sender_email") or "").strip().lower(),
                        (data.get("company_name") or "").strip(),
                        (data.get("company_website") or "").strip(),
                        (data.get("designation") or "").strip(),
                        (data.get("company_description") or "").strip(),
                        (data.get("products_services") or "").strip(),
                        (data.get("usp") or "").strip(),
                        (data.get("target_customer_profile") or "").strip(),
                        (data.get("value_proposition") or "").strip(),
                        (data.get("preferred_tone") or "professional").strip(),
                        (data.get("default_signature") or "").strip(),
                        is_default,
                        tenant_id,
                        now,
                        now,
                    ),
                )
        finally:
            conn.close()
    return get_sender_profile(profile_id, db_path=db_path) or {}


def get_sender_profile(profile_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    init_db(db_path)
    if not profile_id:
        return None
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM email_sender_profiles WHERE profile_id = ?", (profile_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["is_default"] = bool(d.get("is_default", 0))
            return d
        finally:
            conn.close()


def get_default_sender_profile(tenant_id: str = "default", db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    init_db(db_path)
    clean_tenant = (tenant_id or "default").strip() or "default"
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                """
                SELECT * FROM email_sender_profiles
                WHERE COALESCE(tenant_id, 'default') = ?
                ORDER BY is_default DESC, updated_at DESC
                LIMIT 1
                """,
                (clean_tenant,),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["is_default"] = bool(d.get("is_default", 0))
            return d
        finally:
            conn.close()


def list_sender_profiles(tenant_id: str = "", db_path: str = DATABASE_PATH) -> list[dict[str, Any]]:
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            if tenant_id.strip():
                rows = conn.execute(
                    "SELECT * FROM email_sender_profiles WHERE COALESCE(tenant_id, 'default') = ? ORDER BY is_default DESC, updated_at DESC",
                    (tenant_id.strip(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM email_sender_profiles ORDER BY is_default DESC, updated_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["is_default"] = bool(d.get("is_default", 0))
                out.append(d)
            return out
        finally:
            conn.close()


def delete_sender_profile(profile_id: str, db_path: str = DATABASE_PATH) -> bool:
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute("DELETE FROM email_sender_profiles WHERE profile_id = ?", (profile_id,))
                return cur.rowcount > 0
        finally:
            conn.close()


# =========================================================================
# Email Campaigns
# =========================================================================

def create_email_campaign(data: dict[str, Any], db_path: str = DATABASE_PATH) -> dict[str, Any]:
    init_db(db_path)
    now = _now_iso()
    campaign_id = (data.get("campaign_id") or "").strip() or f"ecamp_{uuid.uuid4().hex[:12]}"
    tenant_id = (data.get("tenant_id") or "default").strip() or "default"

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO email_campaigns (
                        campaign_id, campaign_name, objective, source_scrape_campaign_id,
                        sender_profile_id, sender_profile_json, target_industry, target_city,
                        selected_company_ids_json, qualification_filters_json,
                        promoted_offering, value_proposition, email_tone, call_to_action,
                        max_recipients, daily_sending_limit, generation_settings_json,
                        approval_mode, auto_send_enabled, status,
                        total_selected_leads, total_eligible_leads,
                        tenant_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        campaign_id,
                        (data.get("campaign_name") or "").strip(),
                        (data.get("objective") or "").strip(),
                        (data.get("source_scrape_campaign_id") or "").strip(),
                        (data.get("sender_profile_id") or "").strip(),
                        json.dumps(data.get("sender_profile") or {}),
                        (data.get("target_industry") or "").strip(),
                        (data.get("target_city") or "").strip(),
                        json.dumps(data.get("selected_company_ids") or []),
                        json.dumps(data.get("qualification_filters") or {}),
                        (data.get("promoted_offering") or "").strip(),
                        (data.get("value_proposition") or "").strip(),
                        (data.get("email_tone") or "professional").strip(),
                        (data.get("call_to_action") or "").strip(),
                        int(data.get("max_recipients") or 50),
                        int(data.get("daily_sending_limit") or 25),
                        json.dumps(data.get("generation_settings") or {}),
                        (data.get("approval_mode") or "manual").strip(),
                        1 if data.get("auto_send_enabled") else 0,
                        (data.get("status") or "draft").strip(),
                        int(data.get("total_selected_leads") or 0),
                        int(data.get("total_eligible_leads") or 0),
                        tenant_id,
                        now,
                        now,
                    ),
                )
        finally:
            conn.close()
    return get_email_campaign(campaign_id, db_path=db_path) or {}


def get_email_campaign(campaign_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    init_db(db_path)
    if not campaign_id:
        return None
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM email_campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
            return _hydrate_campaign(row) if row else None
        finally:
            conn.close()


def list_email_campaigns(tenant_id: str = "", limit: int = 100, db_path: str = DATABASE_PATH) -> list[dict[str, Any]]:
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            if tenant_id.strip():
                rows = conn.execute(
                    "SELECT * FROM email_campaigns WHERE COALESCE(tenant_id, 'default') = ? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id.strip(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM email_campaigns ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [_hydrate_campaign(r) for r in rows]
        finally:
            conn.close()


def update_email_campaign(campaign_id: str, db_path: str = DATABASE_PATH, **updates: Any) -> Optional[dict[str, Any]]:
    init_db(db_path)
    if not updates:
        return get_email_campaign(campaign_id, db_path=db_path)
    clean: dict[str, Any] = {}
    for k, v in updates.items():
        if k == "sender_profile":
            clean["sender_profile_json"] = json.dumps(v or {})
        elif k == "selected_company_ids":
            clean["selected_company_ids_json"] = json.dumps(v or [])
        elif k == "qualification_filters":
            clean["qualification_filters_json"] = json.dumps(v or {})
        elif k == "generation_settings":
            clean["generation_settings_json"] = json.dumps(v or {})
        elif k == "auto_send_enabled":
            clean["auto_send_enabled"] = 1 if v else 0
        else:
            clean[k] = v
    clean["updated_at"] = _now_iso()
    fields = [f"{k} = ?" for k in clean]
    vals = list(clean.values()) + [campaign_id]
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(f"UPDATE email_campaigns SET {', '.join(fields)} WHERE campaign_id = ?", vals)
        finally:
            conn.close()
    return get_email_campaign(campaign_id, db_path=db_path)


def sync_campaign_counters(campaign_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    """Recalculate campaign message counters directly from email_messages."""
    init_db(db_path)
    now = _now_iso()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_generated,
                    SUM(CASE WHEN approval_status = 'approved' THEN 1 ELSE 0 END) AS total_approved,
                    SUM(CASE WHEN email_status IN ('queued', 'sending', 'retry_scheduled') THEN 1 ELSE 0 END) AS total_queued,
                    SUM(CASE WHEN email_status = 'sent' THEN 1 ELSE 0 END) AS total_sent,
                    SUM(CASE WHEN email_status IN ('failed', 'ambiguous') THEN 1 ELSE 0 END) AS total_failed,
                    SUM(CASE WHEN email_status = 'suppressed' THEN 1 ELSE 0 END) AS total_suppressed
                FROM email_messages
                WHERE campaign_id = ?
                """,
                (campaign_id,),
            ).fetchone()
            camp = conn.execute("SELECT status FROM email_campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
            if not camp or not row:
                return None

            gen = int(row["total_generated"] or 0)
            appr = int(row["total_approved"] or 0)
            queued = int(row["total_queued"] or 0)
            sent = int(row["total_sent"] or 0)
            failed = int(row["total_failed"] or 0)
            supp = int(row["total_suppressed"] or 0)
            curr_status = camp["status"]
            new_status = curr_status
            completed_at = ""
            if curr_status in ("queued", "sending") and queued == 0 and gen > 0:
                if sent > 0 or failed > 0:
                    new_status = "completed"
                    completed_at = now
            with conn:
                conn.execute(
                    """
                    UPDATE email_campaigns
                    SET total_generated_emails = ?,
                        total_approved_emails = ?,
                        total_queued_emails = ?,
                        total_sent_emails = ?,
                        total_failed_emails = ?,
                        total_suppressed_emails = ?,
                        status = ?,
                        completed_at = CASE WHEN ? != '' THEN ? ELSE completed_at END,
                        updated_at = ?
                    WHERE campaign_id = ?
                    """,
                    (gen, appr, queued, sent, failed, supp, new_status, completed_at, completed_at, now, campaign_id),
                )
        finally:
            conn.close()
    return get_email_campaign(campaign_id, db_path=db_path)


# =========================================================================
# Email Messages
# =========================================================================

def upsert_email_message(msg: dict[str, Any], db_path: str = DATABASE_PATH) -> dict[str, Any]:
    """Insert or update a draft email message while preserving sent/queued messages."""
    init_db(db_path)
    now = _now_iso()
    email_id = (msg.get("email_id") or "").strip() or f"emsg_{uuid.uuid4().hex[:12]}"
    campaign_id = msg["campaign_id"]
    company_id = msg["company_id"]
    recipient_email = msg["recipient_email"].strip().lower()
    followup_step = int(msg.get("followup_step") or 0)
    idempotency_key = msg.get("idempotency_key") or f"idem:{campaign_id}:{company_id}:{recipient_email}:step{followup_step}"
    unsubscribe_token = msg.get("unsubscribe_token") or uuid.uuid4().hex

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            existing = conn.execute(
                """
                SELECT email_id, email_status FROM email_messages
                WHERE campaign_id = ? AND company_id = ? AND LOWER(recipient_email) = LOWER(?) AND followup_step = ?
                """,
                (campaign_id, company_id, recipient_email, followup_step),
            ).fetchone()
            with conn:
                if existing:
                    if existing["email_status"] in ("sent", "sending", "queued", "ambiguous"):
                        return get_email_message(existing["email_id"], db_path=db_path) or {}
                    email_id = existing["email_id"]
                    conn.execute(
                        """
                        UPDATE email_messages
                        SET recipient_name = ?,
                            recipient_role = ?,
                            recipient_company = ?,
                            subject = ?,
                            body_text = ?,
                            body_html = ?,
                            personalization_context_json = ?,
                            evidence_references_json = ?,
                            cde_run_id = ?,
                            email_status = ?,
                            approval_status = ?,
                            updated_at = ?
                        WHERE email_id = ?
                        """,
                        (
                            msg.get("recipient_name", ""),
                            msg.get("recipient_role", ""),
                            msg.get("recipient_company", ""),
                            msg["subject"],
                            msg["body_text"],
                            msg.get("body_html", ""),
                            json.dumps(msg.get("personalization_context") or {}),
                            json.dumps(msg.get("evidence_references") or []),
                            msg.get("cde_run_id", ""),
                            msg.get("email_status", "draft"),
                            msg.get("approval_status", "pending"),
                            now,
                            email_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO email_messages (
                            email_id, campaign_id, company_id, recipient_email,
                            recipient_name, recipient_role, recipient_company,
                            subject, body_text, body_html,
                            personalization_context_json, evidence_references_json,
                            cde_run_id, email_status, approval_status, provider_name,
                            idempotency_key, unsubscribe_token, max_retries,
                            is_followup, parent_email_id, followup_step,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            email_id,
                            campaign_id,
                            company_id,
                            recipient_email,
                            msg.get("recipient_name", ""),
                            msg.get("recipient_role", ""),
                            msg.get("recipient_company", ""),
                            msg["subject"],
                            msg["body_text"],
                            msg.get("body_html", ""),
                            json.dumps(msg.get("personalization_context") or {}),
                            json.dumps(msg.get("evidence_references") or []),
                            msg.get("cde_run_id", ""),
                            msg.get("email_status", "draft"),
                            msg.get("approval_status", "pending"),
                            msg.get("provider_name", "smtp"),
                            idempotency_key,
                            unsubscribe_token,
                            int(msg.get("max_retries", 3)),
                            1 if msg.get("is_followup") else 0,
                            msg.get("parent_email_id", ""),
                            followup_step,
                            now,
                            now,
                        ),
                    )
        finally:
            conn.close()
    sync_campaign_counters(campaign_id, db_path=db_path)
    return get_email_message(email_id, db_path=db_path) or {}


def get_email_message(email_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    init_db(db_path)
    if not email_id:
        return None
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                """
                SELECT m.*, c.city AS company_city, c.industry_category AS company_industry,
                       c.website AS company_website, c.lead_quality_score, c.cde_score,
                       c.cde_tier, c.unified_priority_score, c.priority_band
                FROM email_messages m
                LEFT JOIN companies c ON m.company_id = c.company_id
                WHERE m.email_id = ?
                """,
                (email_id,),
            ).fetchone()
            return _hydrate_message(row) if row else None
        finally:
            conn.close()


def get_email_message_by_unsubscribe_token(token: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    init_db(db_path)
    if not token:
        return None
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM email_messages WHERE unsubscribe_token = ?", (token,)).fetchone()
            return _hydrate_message(row) if row else None
        finally:
            conn.close()


def list_campaign_messages(
    campaign_id: str,
    email_status: str = "",
    approval_status: str = "",
    limit: int = 500,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds = ["m.campaign_id = ?"]
            params: list[Any] = [campaign_id]
            if email_status.strip():
                conds.append("m.email_status = ?")
                params.append(email_status.strip())
            if approval_status.strip():
                conds.append("m.approval_status = ?")
                params.append(approval_status.strip())
            params.append(limit)
            rows = conn.execute(
                f"""
                SELECT m.*, c.city AS company_city, c.industry_category AS company_industry,
                       c.website AS company_website, c.lead_quality_score, c.cde_score,
                       c.cde_tier, c.unified_priority_score, c.priority_band
                FROM email_messages m
                LEFT JOIN companies c ON m.company_id = c.company_id
                WHERE {' AND '.join(conds)}
                ORDER BY m.created_at ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [_hydrate_message(r) for r in rows]
        finally:
            conn.close()


def update_email_message(email_id: str, db_path: str = DATABASE_PATH, **updates: Any) -> Optional[dict[str, Any]]:
    init_db(db_path)
    if not updates:
        return get_email_message(email_id, db_path=db_path)
    clean: dict[str, Any] = {}
    for k, v in updates.items():
        if k == "personalization_context":
            clean["personalization_context_json"] = json.dumps(v or {})
        elif k == "evidence_references":
            clean["evidence_references_json"] = json.dumps(v or [])
        else:
            clean[k] = v
    clean["updated_at"] = _now_iso()
    fields = [f"{k} = ?" for k in clean]
    vals = list(clean.values()) + [email_id]
    camp_id = ""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT campaign_id FROM email_messages WHERE email_id = ?", (email_id,)).fetchone()
            if not row:
                return None
            camp_id = row["campaign_id"]
            with conn:
                conn.execute(f"UPDATE email_messages SET {', '.join(fields)} WHERE email_id = ?", vals)
        finally:
            conn.close()
    if camp_id:
        sync_campaign_counters(camp_id, db_path=db_path)
    return get_email_message(email_id, db_path=db_path)


# =========================================================================
# Automation Rules & Executions
# =========================================================================

def save_automation_rule(data: dict[str, Any], db_path: str = DATABASE_PATH) -> dict[str, Any]:
    init_db(db_path)
    now = _now_iso()
    rule_id = (data.get("rule_id") or "").strip() or f"erule_{uuid.uuid4().hex[:10]}"
    tenant_id = (data.get("tenant_id") or "default").strip() or "default"
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO email_automation_rules (
                        rule_id, rule_name, enabled, target_city, target_industry,
                        sender_profile_id, promoted_offering, value_proposition,
                        email_tone, call_to_action, qualification_filters_json,
                        max_recipients, daily_sending_limit, approval_mode,
                        auto_send_enabled, tenant_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(rule_id) DO UPDATE SET
                        rule_name = excluded.rule_name,
                        enabled = excluded.enabled,
                        target_city = excluded.target_city,
                        target_industry = excluded.target_industry,
                        sender_profile_id = excluded.sender_profile_id,
                        promoted_offering = excluded.promoted_offering,
                        value_proposition = excluded.value_proposition,
                        email_tone = excluded.email_tone,
                        call_to_action = excluded.call_to_action,
                        qualification_filters_json = excluded.qualification_filters_json,
                        max_recipients = excluded.max_recipients,
                        daily_sending_limit = excluded.daily_sending_limit,
                        approval_mode = excluded.approval_mode,
                        auto_send_enabled = excluded.auto_send_enabled,
                        updated_at = excluded.updated_at
                    """,
                    (
                        rule_id,
                        data["rule_name"].strip(),
                        1 if data.get("enabled", True) else 0,
                        (data.get("target_city") or "*").strip(),
                        (data.get("target_industry") or "*").strip(),
                        data["sender_profile_id"].strip(),
                        (data.get("promoted_offering") or "").strip(),
                        (data.get("value_proposition") or "").strip(),
                        (data.get("email_tone") or "professional").strip(),
                        (data.get("call_to_action") or "").strip(),
                        json.dumps(data.get("qualification_filters") or {}),
                        int(data.get("max_recipients") or 25),
                        int(data.get("daily_sending_limit") or 25),
                        (data.get("approval_mode") or "manual").strip(),
                        1 if data.get("auto_send_enabled") else 0,
                        tenant_id,
                        now,
                        now,
                    ),
                )
        finally:
            conn.close()
    rules = list_automation_rules(db_path=db_path)
    return next((r for r in rules if r["rule_id"] == rule_id), {})


def list_automation_rules(enabled_only: bool = False, tenant_id: str = "", db_path: str = DATABASE_PATH) -> list[dict[str, Any]]:
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds = []
            params: list[Any] = []
            if enabled_only:
                conds.append("enabled = 1")
            if tenant_id.strip():
                conds.append("COALESCE(tenant_id, 'default') = ?")
                params.append(tenant_id.strip())
            where = f"WHERE {' AND '.join(conds)}" if conds else ""
            rows = conn.execute(f"SELECT * FROM email_automation_rules {where} ORDER BY updated_at DESC", params).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["enabled"] = bool(d.get("enabled", 1))
                d["auto_send_enabled"] = bool(d.get("auto_send_enabled", 0))
                d["qualification_filters"] = _json_loads(d.pop("qualification_filters_json", "{}"), {})
                out.append(d)
            return out
        finally:
            conn.close()
