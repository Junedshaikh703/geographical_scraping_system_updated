"""Audit logging, campaign analytics, and CSV export for Email Outreach."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, init_db


def record_email_event(
    event_type: str,
    campaign_id: str = "",
    email_id: str = "",
    company_id: str = "",
    recipient_email: str = "",
    details: Optional[dict[str, Any]] = None,
    db_path: str = DATABASE_PATH,
) -> int:
    """Append an auditable event to email_events."""
    init_db(db_path)
    now = datetime.now(timezone.utc).isoformat()
    safe_details = dict(details or {})
    # Defensive scrub: never allow password-like fields into event logs
    for bad_key in ("password", "smtp_password", "api_key", "secret", "token"):
        if bad_key in safe_details:
            safe_details[bad_key] = "[REDACTED]"
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO email_events (
                        campaign_id, email_id, company_id, recipient_email,
                        event_type, details_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        campaign_id or "",
                        email_id or "",
                        company_id or "",
                        (recipient_email or "").strip().lower(),
                        event_type,
                        json.dumps(safe_details, default=str),
                        now,
                    ),
                )
                return int(cur.lastrowid or 0)
        finally:
            conn.close()


def list_email_events(
    campaign_id: str = "",
    email_id: str = "",
    event_type: str = "",
    limit: int = 100,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Retrieve recent email outreach audit events."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds: list[str] = []
            params: list[Any] = []
            if campaign_id.strip():
                conds.append("campaign_id = ?")
                params.append(campaign_id.strip())
            if email_id.strip():
                conds.append("email_id = ?")
                params.append(email_id.strip())
            if event_type.strip():
                conds.append("event_type = ?")
                params.append(event_type.strip())
            where = f"WHERE {' AND '.join(conds)}" if conds else ""
            params.append(max(1, min(1000, int(limit))))
            rows = conn.execute(
                f"SELECT * FROM email_events {where} ORDER BY event_id DESC LIMIT ?",
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                raw_det = d.pop("details_json", "{}")
                try:
                    d["details"] = json.loads(raw_det) if isinstance(raw_det, str) else (raw_det or {})
                except Exception:
                    d["details"] = {}
                out.append(d)
            return out
        finally:
            conn.close()


def get_campaign_analytics(campaign_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    """Compute honest campaign analytics from persisted campaign, message, and event rows."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            camp_row = conn.execute("SELECT * FROM email_campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
            if not camp_row:
                return None
            camp = dict(camp_row)
            counts = conn.execute(
                """
                SELECT
                    COUNT(*) AS generated,
                    SUM(CASE WHEN approval_status = 'pending' AND email_status = 'draft' THEN 1 ELSE 0 END) AS awaiting_approval,
                    SUM(CASE WHEN approval_status = 'approved' THEN 1 ELSE 0 END) AS approved,
                    SUM(CASE WHEN approval_status = 'rejected' OR email_status = 'rejected' THEN 1 ELSE 0 END) AS rejected,
                    SUM(CASE WHEN email_status IN ('queued', 'sending', 'retry_scheduled') THEN 1 ELSE 0 END) AS queued,
                    SUM(CASE WHEN email_status = 'sent' THEN 1 ELSE 0 END) AS sent_accepted,
                    SUM(CASE WHEN email_status = 'failed' THEN 1 ELSE 0 END) AS failed,
                    SUM(CASE WHEN email_status = 'ambiguous' THEN 1 ELSE 0 END) AS ambiguous,
                    SUM(CASE WHEN email_status = 'suppressed' THEN 1 ELSE 0 END) AS suppressed,
                    SUM(CASE WHEN email_status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled,
                    COALESCE(SUM(retry_count), 0) AS retry_attempts
                FROM email_messages
                WHERE campaign_id = ?
                """,
                (campaign_id,),
            ).fetchone()
            retry_events_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM email_events WHERE campaign_id = ? AND event_type = 'retry_scheduled'",
                (campaign_id,),
            ).fetchone()
            suppressed_events_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM email_events WHERE campaign_id = ? AND event_type IN ('suppressed_blocked', 'opt_out_recorded')",
                (campaign_id,),
            ).fetchone()
            followup_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END) AS scheduled,
                    SUM(CASE WHEN status LIKE 'cancelled%' THEN 1 ELSE 0 END) AS cancelled
                FROM email_followups WHERE campaign_id = ?
                """,
                (campaign_id,),
            ).fetchone()
        finally:
            conn.close()

    sent_accepted = int((counts["sent_accepted"] if counts else 0) or 0)
    failed = int((counts["failed"] if counts else 0) or 0)
    ambiguous = int((counts["ambiguous"] if counts else 0) or 0)
    msg_suppressed = int((counts["suppressed"] if counts else 0) or 0)
    evt_suppressed = int((suppressed_events_row["cnt"] if suppressed_events_row else 0) or 0)
    retry_attempts = max(
        int((counts["retry_attempts"] if counts else 0) or 0),
        int((retry_events_row["cnt"] if retry_events_row else 0) or 0),
    )

    return {
        "campaign_id": campaign_id,
        "campaign_name": camp.get("campaign_name", ""),
        "status": camp.get("status", "draft"),
        "approval_mode": camp.get("approval_mode", "manual"),
        "auto_send_enabled": bool(camp.get("auto_send_enabled", 0)),
        "total_leads_selected": int(camp.get("total_selected_leads") or 0),
        "eligible_recipients": int(camp.get("total_eligible_leads") or 0),
        "emails_generated": int((counts["generated"] if counts else 0) or 0),
        "emails_awaiting_approval": int((counts["awaiting_approval"] if counts else 0) or 0),
        "emails_approved": int((counts["approved"] if counts else 0) or 0),
        "emails_rejected": int((counts["rejected"] if counts else 0) or 0),
        "emails_queued": int((counts["queued"] if counts else 0) or 0),
        "emails_sent": sent_accepted,
        "emails_accepted_by_smtp": sent_accepted,
        "emails_failed": failed,
        "emails_ambiguous": ambiguous,
        "emails_suppressed": max(msg_suppressed, evt_suppressed),
        "emails_cancelled": int((counts["cancelled"] if counts else 0) or 0),
        "retry_attempts": retry_attempts,
        "followups": {
            "total": int((followup_row["total"] if followup_row else 0) or 0),
            "scheduled": int((followup_row["scheduled"] if followup_row else 0) or 0),
            "cancelled": int((followup_row["cancelled"] if followup_row else 0) or 0),
        },
        "delivery_semantics_note": (
            "SMTP acceptance ('emails_accepted_by_smtp') confirms handoff to the configured mail relay only; "
            "it does not guarantee final inbox placement. Open, click, and reply telemetry are not fabricated."
        ),
        "created_at": camp.get("created_at", ""),
        "updated_at": camp.get("updated_at", ""),
        "completed_at": camp.get("completed_at", ""),
    }


def export_campaign_results_csv(campaign_id: str, db_path: str = DATABASE_PATH) -> str:
    """Export email campaign messages and delivery outcomes as UTF-8 BOM CSV text."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                """
                SELECT
                    m.email_id, m.campaign_id, m.company_id, m.recipient_company,
                    m.recipient_name, m.recipient_role, m.recipient_email,
                    c.city, c.industry_category, c.lead_quality_score, c.cde_score,
                    c.cde_tier, c.unified_priority_score, c.priority_band,
                    m.subject, m.approval_status, m.email_status,
                    m.provider_name, m.provider_message_id, m.provider_response,
                    m.retry_count, m.last_error, m.sent_at, m.created_at, m.updated_at
                FROM email_messages m
                LEFT JOIN companies c ON m.company_id = c.company_id
                WHERE m.campaign_id = ?
                ORDER BY m.created_at ASC
                """,
                (campaign_id,),
            ).fetchall()
        finally:
            conn.close()

    fields = [
        "email_id", "campaign_id", "company_id", "recipient_company",
        "recipient_name", "recipient_role", "recipient_email",
        "city", "industry_category", "lead_quality_score", "cde_score",
        "cde_tier", "unified_priority_score", "priority_band",
        "subject", "approval_status", "email_status",
        "provider_name", "provider_message_id", "provider_response",
        "retry_count", "last_error", "sent_at", "created_at", "updated_at",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow(dict(r))
    return "\ufeff" + buf.getvalue()
