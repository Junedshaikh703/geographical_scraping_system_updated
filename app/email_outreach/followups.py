"""Extensible Follow-up Management with opt-out and reply-detection safeguards."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, init_db

from .config import get_email_settings
from .email_suppression import is_email_suppressed, normalize_email
from .email_templates import extract_greeting_name, format_sender_signature
from .email_tracking import record_email_event
from .persistence import get_email_campaign, get_email_message, get_sender_profile, upsert_email_message


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def schedule_followups_for_campaign(
    campaign_id: str,
    *,
    email_ids: Optional[list[str]] = None,
    delay_days: int = 3,
    step_number: int = 1,
    template_name: str = "gentle_checkin",
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Schedule review-gated follow-ups for previously sent initial outreach messages."""
    init_db(db_path)
    camp = get_email_campaign(campaign_id, db_path=db_path)
    if not camp:
        raise ValueError(f"Email campaign '{campaign_id}' not found.")
    if camp["status"] == "cancelled":
        raise ValueError("Cannot schedule follow-ups for a cancelled campaign.")

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    sched_iso = (now_dt + timedelta(days=max(1, int(delay_days)))).isoformat()

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds = ["campaign_id = ?", "email_status = 'sent'", "is_followup = 0"]
            params: list[Any] = [campaign_id]
            if email_ids:
                clean_ids = [e.strip() for e in email_ids if e and e.strip()]
                if clean_ids:
                    placeholders = ",".join("?" for _ in clean_ids)
                    conds.append(f"email_id IN ({placeholders})")
                    params.extend(clean_ids)
            sent_rows = conn.execute(
                f"SELECT * FROM email_messages WHERE {' AND '.join(conds)}",
                params,
            ).fetchall()

            scheduled: list[dict[str, Any]] = []
            skipped: list[dict[str, str]] = []
            with conn:
                for r in sent_rows:
                    eid = r["email_id"]
                    rec_email = normalize_email(r["recipient_email"])
                    if is_email_suppressed(rec_email, db_path=db_path):
                        skipped.append({"email_id": eid, "reason": "suppressed_recipient"})
                        continue
                    exists = conn.execute(
                        "SELECT followup_id FROM email_followups WHERE parent_email_id = ? AND step_number = ?",
                        (eid, int(step_number)),
                    ).fetchone()
                    if exists:
                        skipped.append({"email_id": eid, "reason": "followup_already_scheduled"})
                        continue
                    fid = f"fup_{uuid.uuid4().hex[:12]}"
                    conn.execute(
                        """
                        INSERT INTO email_followups (
                            followup_id, campaign_id, parent_email_id, company_id, recipient_email,
                            step_number, delay_days, scheduled_for, template_name, status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', ?, ?)
                        """,
                        (
                            fid,
                            campaign_id,
                            eid,
                            r["company_id"],
                            rec_email,
                            int(step_number),
                            int(delay_days),
                            sched_iso,
                            template_name,
                            now_iso,
                            now_iso,
                        ),
                    )
                    scheduled.append({
                        "followup_id": fid,
                        "parent_email_id": eid,
                        "recipient_email": rec_email,
                        "scheduled_for": sched_iso,
                        "step_number": int(step_number),
                    })
        finally:
            conn.close()

    for item in scheduled:
        record_email_event(
            "followup_scheduled",
            campaign_id=campaign_id,
            email_id=item["parent_email_id"],
            recipient_email=item["recipient_email"],
            details=item,
            db_path=db_path,
        )
    return {"scheduled_count": len(scheduled), "scheduled": scheduled, "skipped": skipped}


def list_followups(
    campaign_id: str = "",
    status: str = "",
    limit: int = 200,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds: list[str] = []
            params: list[Any] = []
            if campaign_id.strip():
                conds.append("campaign_id = ?")
                params.append(campaign_id.strip())
            if status.strip():
                conds.append("status = ?")
                params.append(status.strip())
            where = f"WHERE {' AND '.join(conds)}" if conds else ""
            params.append(max(1, min(1000, int(limit))))
            rows = conn.execute(
                f"SELECT * FROM email_followups {where} ORDER BY scheduled_for ASC LIMIT ?",
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["reply_detected"] = bool(d.get("reply_detected", 0))
                out.append(d)
            return out
        finally:
            conn.close()


def mark_reply_detected(
    *,
    followup_id: str = "",
    recipient_email: str = "",
    detection_source: str = "operator_verified",
    notes: str = "",
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Cancel scheduled follow-ups when a reply is detected for a recipient or follow-up."""
    init_db(db_path)
    now = _now_iso()
    target_email = normalize_email(recipient_email)

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            if followup_id and not target_email:
                row = conn.execute("SELECT recipient_email FROM email_followups WHERE followup_id = ?", (followup_id,)).fetchone()
                if not row:
                    raise ValueError(f"Follow-up '{followup_id}' not found.")
                target_email = normalize_email(row["recipient_email"])
            if not target_email:
                raise ValueError("followup_id or recipient_email is required.")

            with conn:
                cur = conn.execute(
                    """
                    UPDATE email_followups
                    SET status = 'cancelled_reply_detected',
                        reply_detected = 1,
                        reply_detection_source = ?,
                        cancellation_reason = ?,
                        updated_at = ?
                    WHERE LOWER(recipient_email) = ?
                      AND status IN ('scheduled', 'paused', 'ready_for_review')
                    """,
                    (detection_source, notes or f"Reply detected via {detection_source}", now, target_email),
                )
                cancelled_count = cur.rowcount
        finally:
            conn.close()

    record_email_event(
        "followup_cancelled",
        recipient_email=target_email,
        details={"reason": "reply_detected", "source": detection_source, "cancelled_count": cancelled_count},
        db_path=db_path,
    )
    return {"recipient_email": target_email, "cancelled_count": cancelled_count, "reply_detected": True}


def cancel_followup(followup_id: str, reason: str = "Cancelled manually", db_path: str = DATABASE_PATH) -> dict[str, Any]:
    init_db(db_path)
    now = _now_iso()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute(
                    """
                    UPDATE email_followups
                    SET status = 'cancelled_manual',
                        cancellation_reason = ?,
                        updated_at = ?
                    WHERE followup_id = ? AND status IN ('scheduled', 'paused', 'ready_for_review')
                    """,
                    (reason, now, followup_id),
                )
                if cur.rowcount == 0:
                    raise ValueError(f"Follow-up '{followup_id}' not found or already finalized.")
            row = conn.execute("SELECT * FROM email_followups WHERE followup_id = ?", (followup_id,)).fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()


def prepare_followup_draft(followup_id: str, db_path: str = DATABASE_PATH) -> dict[str, Any]:
    """Generate a review-required follow-up draft referencing previous email context (never auto-sends)."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM email_followups WHERE followup_id = ?", (followup_id,)).fetchone()
            if not row:
                raise ValueError(f"Follow-up '{followup_id}' not found.")
            fup = dict(row)
        finally:
            conn.close()

    if fup["reply_detected"]:
        raise ValueError("Follow-up cancelled because a reply was already detected.")
    if is_email_suppressed(fup["recipient_email"], db_path=db_path):
        cancel_followup(followup_id, reason="Recipient suppressed", db_path=db_path)
        raise ValueError("Recipient is permanently suppressed.")
    if fup["status"] not in ("scheduled", "ready_for_review"):
        raise ValueError(f"Cannot prepare draft for follow-up in status '{fup['status']}'.")

    parent_msg = get_email_message(fup["parent_email_id"], db_path=db_path)
    camp = get_email_campaign(fup["campaign_id"], db_path=db_path)
    if not parent_msg or not camp:
        raise ValueError("Parent message or campaign missing.")

    sender = camp.get("sender_profile") or get_sender_profile(camp.get("sender_profile_id", ""), db_path=db_path) or {}
    cfg = get_email_settings(db_path=db_path)
    unsub_tok = uuid.uuid4().hex
    unsub_url = f"{cfg.public_base_url}/api/email/unsubscribe/{unsub_tok}"
    sig = format_sender_signature(sender)
    greeting = (
        f"Hi {extract_greeting_name(parent_msg['recipient_name'])},"
        if parent_msg.get("recipient_name")
        else f"Hello {parent_msg.get('recipient_company', 'team')} team,"
    )

    subject = f"Re: {parent_msg['subject']}"
    body_text = (
        f"{greeting}\n\n"
        f"Following up briefly on my earlier note regarding {parent_msg.get('recipient_company', 'your team')} and {sender.get('promoted_offering') or sender.get('products_services') or 'our offering'}.\n\n"
        f"If timing isn't right or you already handle this internally, no problem at all—just let me know.\n\n"
        f"Best regards,\n{sig}\n\n"
        f"---\nPrefer not to receive further emails? Opt out here: {unsub_url}"
    )

    draft = upsert_email_message(
        {
            "campaign_id": fup["campaign_id"],
            "company_id": fup["company_id"],
            "recipient_email": fup["recipient_email"],
            "recipient_name": parent_msg.get("recipient_name", ""),
            "recipient_role": parent_msg.get("recipient_role", ""),
            "recipient_company": parent_msg.get("recipient_company", ""),
            "subject": subject,
            "body_text": body_text,
            "personalization_context": {
                "generation_mode": "followup_template",
                "template_name": fup["template_name"],
                "parent_email_id": parent_msg["email_id"],
                "parent_subject": parent_msg["subject"],
                "personalization_explanation": f"Follow-up step {fup['step_number']} referencing previous email {parent_msg['email_id']}. Requires explicit approval before queuing.",
            },
            "evidence_references": parent_msg.get("evidence_references", []),
            "cde_run_id": parent_msg.get("cde_run_id", ""),
            "email_status": "draft",
            "approval_status": "pending",
            "unsubscribe_token": unsub_tok,
            "is_followup": True,
            "parent_email_id": parent_msg["email_id"],
            "followup_step": int(fup["step_number"]),
        },
        db_path=db_path,
    )
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE email_followups SET status = 'ready_for_review', generated_email_id = ?, updated_at = ? WHERE followup_id = ?",
                    (draft["email_id"], _now_iso(), followup_id),
                )
        finally:
            conn.close()
    return {"followup_id": followup_id, "draft_email": draft}
