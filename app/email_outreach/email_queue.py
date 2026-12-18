"""Persistent SQLite-backed email sending queue with idempotency, rate limits, backoff, and crash recovery."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, init_db

from .config import EmailOutreachSettings, get_email_settings
from .email_provider import BaseEmailProvider, OutboundEmailPayload
from .email_suppression import is_email_suppressed, normalize_email
from .email_tracking import record_email_event
from .email_validation import validate_email_syntax
from .persistence import get_email_campaign, sync_campaign_counters


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc_day_start_iso() -> str:
    now = datetime.now(timezone.utc)
    return datetime(now.year, now.month, now.day, tzinfo=timezone.utc).isoformat()


def recover_stale_in_flight_messages(db_path: str = DATABASE_PATH) -> dict[str, int]:
    """Recover messages interrupted mid-flight after an unexpected server restart."""
    init_db(db_path)
    now = _now_iso()
    reset_to_queued = 0
    marked_ambiguous = 0
    affected_campaigns: set[str] = set()

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT email_id, campaign_id, recipient_email, dispatch_phase FROM email_messages WHERE email_status = 'sending'"
            ).fetchall()
            with conn:
                for r in rows:
                    eid = r["email_id"]
                    cid = r["campaign_id"]
                    phase = (r["dispatch_phase"] or "").strip()
                    affected_campaigns.add(cid)
                    if phase == "transmitting_smtp":
                        # Crash occurred after SMTP transmission began; never auto-retry blindly
                        conn.execute(
                            """
                            UPDATE email_messages
                            SET email_status = 'ambiguous',
                                dispatch_phase = 'ambiguous_after_restart',
                                locked_at = '',
                                last_error = 'Application restarted while SMTP transmission was in flight; verify before resending.',
                                updated_at = ?
                            WHERE email_id = ?
                            """,
                            (now, eid),
                        )
                        marked_ambiguous += 1
                    else:
                        conn.execute(
                            """
                            UPDATE email_messages
                            SET email_status = 'queued',
                                dispatch_phase = '',
                                locked_at = '',
                                next_attempt_at = ?,
                                updated_at = ?
                            WHERE email_id = ?
                            """,
                            (time.time(), now, eid),
                        )
                        reset_to_queued += 1
        finally:
            conn.close()

    for cid in affected_campaigns:
        sync_campaign_counters(cid, db_path=db_path)
    if reset_to_queued or marked_ambiguous:
        record_email_event(
            event_type="queue_restart_recovery",
            details={"reset_to_queued": reset_to_queued, "marked_ambiguous": marked_ambiguous},
            db_path=db_path,
        )
    return {"reset_to_queued": reset_to_queued, "marked_ambiguous": marked_ambiguous}


def enqueue_approved_messages(
    campaign_id: str,
    email_ids: Optional[list[str]] = None,
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Move approved messages for an active campaign into the persistent sending queue."""
    init_db(db_path)
    camp = get_email_campaign(campaign_id, db_path=db_path)
    if not camp:
        raise ValueError(f"Email campaign '{campaign_id}' not found.")
    if camp["status"] == "cancelled":
        raise ValueError("Cannot queue messages for a cancelled campaign.")

    now = _now_iso()
    now_ts = time.time()
    queued_ids: list[str] = []
    skipped: list[dict[str, str]] = []

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds = ["campaign_id = ?"]
            params: list[Any] = [campaign_id]
            if email_ids:
                clean_ids = [e.strip() for e in email_ids if e and e.strip()]
                if clean_ids:
                    placeholders = ",".join("?" for _ in clean_ids)
                    conds.append(f"email_id IN ({placeholders})")
                    params.extend(clean_ids)
            rows = conn.execute(
                f"SELECT * FROM email_messages WHERE {' AND '.join(conds)} ORDER BY created_at ASC",
                params,
            ).fetchall()

            with conn:
                for r in rows:
                    eid = r["email_id"]
                    status = r["email_status"]
                    appr = r["approval_status"]
                    rec_email = normalize_email(r["recipient_email"])
                    if status in ("sent", "queued", "sending", "ambiguous"):
                        skipped.append({"email_id": eid, "reason": f"already_{status}"})
                        continue
                    if appr != "approved":
                        skipped.append({"email_id": eid, "reason": f"approval_{appr}"})
                        continue
                    if is_email_suppressed(rec_email, db_path=db_path):
                        conn.execute(
                            "UPDATE email_messages SET email_status = 'suppressed', last_error = 'Recipient suppressed', updated_at = ? WHERE email_id = ?",
                            (now, eid),
                        )
                        skipped.append({"email_id": eid, "reason": "suppressed_recipient"})
                        continue
                    conn.execute(
                        """
                        UPDATE email_messages
                        SET email_status = 'queued',
                            dispatch_phase = '',
                            next_attempt_at = ?,
                            last_error = '',
                            updated_at = ?
                        WHERE email_id = ?
                        """,
                        (now_ts, now, eid),
                    )
                    queued_ids.append(eid)

                if queued_ids:
                    conn.execute(
                        "UPDATE email_campaigns SET status = CASE WHEN status = 'paused' THEN 'paused' ELSE 'queued' END, updated_at = ? WHERE campaign_id = ?",
                        (now, campaign_id),
                    )
        finally:
            conn.close()

    for eid in queued_ids:
        record_email_event(
            event_type="email_queued",
            campaign_id=campaign_id,
            email_id=eid,
            db_path=db_path,
        )
    sync_campaign_counters(campaign_id, db_path=db_path)
    return {
        "campaign_id": campaign_id,
        "queued_count": len(queued_ids),
        "queued_email_ids": queued_ids,
        "skipped": skipped,
    }


def _count_sent_since(day_start_iso: str, campaign_id: str = "", db_path: str = DATABASE_PATH) -> tuple[int, int]:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            g_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM email_messages WHERE email_status = 'sent' AND sent_at >= ?",
                (day_start_iso,),
            ).fetchone()
            c_cnt = 0
            if campaign_id:
                c_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM email_messages WHERE campaign_id = ? AND email_status = 'sent' AND sent_at >= ?",
                    (campaign_id, day_start_iso),
                ).fetchone()
                c_cnt = int((c_row["cnt"] if c_row else 0) or 0)
            return int((g_row["cnt"] if g_row else 0) or 0), c_cnt
        finally:
            conn.close()


def _claim_next_message(
    global_daily_limit: int,
    db_path: str = DATABASE_PATH,
) -> tuple[Optional[dict[str, Any]], bool]:
    """Atomically claim the next due queued/retry message respecting campaign state and daily limits.

    Returns (message_dict_or_none, hit_rate_limit).
    """
    init_db(db_path)
    now_ts = time.time()
    now_iso = _now_iso()
    day_start = _utc_day_start_iso()

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            g_sent, _ = _count_sent_since(day_start, db_path=db_path)
            if g_sent >= global_daily_limit:
                return None, True

            candidates = conn.execute(
                """
                SELECT m.*, c.daily_sending_limit AS campaign_daily_limit,
                       c.status AS campaign_status, c.sender_profile_json
                FROM email_messages m
                INNER JOIN email_campaigns c ON m.campaign_id = c.campaign_id
                WHERE m.email_status IN ('queued', 'retry_scheduled')
                  AND m.approval_status = 'approved'
                  AND m.next_attempt_at <= ?
                  AND c.status IN ('queued', 'sending')
                ORDER BY m.next_attempt_at ASC, m.created_at ASC
                LIMIT 25
                """,
                (now_ts,),
            ).fetchall()

            if not candidates:
                return None, False

            hit_limit = False
            for row in candidates:
                cid = row["campaign_id"]
                camp_limit = int(row["campaign_daily_limit"] or global_daily_limit)
                _, c_sent = _count_sent_since(day_start, campaign_id=cid, db_path=db_path)
                if c_sent >= camp_limit:
                    hit_limit = True
                    continue

                with conn:
                    cur = conn.execute(
                        """
                        UPDATE email_messages
                        SET email_status = 'sending',
                            dispatch_phase = 'claimed',
                            locked_at = ?,
                            updated_at = ?
                        WHERE email_id = ? AND email_status IN ('queued', 'retry_scheduled')
                        """,
                        (now_iso, now_iso, row["email_id"]),
                    )
                    if cur.rowcount == 0:
                        continue
                    conn.execute(
                        "UPDATE email_campaigns SET status = 'sending', updated_at = ? WHERE campaign_id = ? AND status = 'queued'",
                        (now_iso, cid),
                    )
                claimed = dict(row)
                return claimed, False

            return None, hit_limit
        finally:
            conn.close()


def _check_duplicate_before_send(
    email_id: str,
    campaign_id: str,
    company_id: str,
    recipient_email: str,
    followup_step: int,
    db_path: str = DATABASE_PATH,
) -> Optional[str]:
    clean = normalize_email(recipient_email)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                """
                SELECT email_id, email_status FROM email_messages
                WHERE email_id != ?
                  AND campaign_id = ?
                  AND (LOWER(recipient_email) = ? OR company_id = ?)
                  AND followup_step = ?
                  AND email_status IN ('sent', 'ambiguous')
                LIMIT 1
                """,
                (email_id, campaign_id, clean, company_id, followup_step),
            ).fetchone()
            if row:
                return f"Duplicate-send guard: {row['email_id']} already {row['email_status']} in campaign."
        finally:
            conn.close()
    return None


def _check_lead_qualification_before_send(company_id: str, db_path: str = DATABASE_PATH) -> Optional[str]:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT verification_status, cde_tier, priority_band FROM companies WHERE company_id = ?",
                (company_id,),
            ).fetchone()
            if not row:
                return "Company record missing"
            if (row["cde_tier"] or "").upper() == "NOT_QUALIFIED":
                return "Lead failed CDE business qualification (NOT_QUALIFIED)"
            if (row["priority_band"] or "").upper() == "REJECTED":
                return "Lead marked REJECTED"
        finally:
            conn.close()
    return None


def process_one_queued_message(
    provider: BaseEmailProvider,
    settings: Optional[EmailOutreachSettings] = None,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Claim and process a single due email from the persistent queue."""
    cfg = settings or get_email_settings(db_path=db_path)
    target_db = db_path or cfg.db_path

    claimed, hit_limit = _claim_next_message(cfg.daily_limit, db_path=target_db)
    if not claimed:
        return {"processed": False, "rate_limited": hit_limit}

    email_id = claimed["email_id"]
    campaign_id = claimed["campaign_id"]
    company_id = claimed["company_id"]
    recipient_email = normalize_email(claimed["recipient_email"])
    now_iso = _now_iso()

    def _finalize(status: str, **cols: Any) -> None:
        sets = ["email_status = ?", "locked_at = ''", "updated_at = ?"]
        vals: list[Any] = [status, _now_iso()]
        for k, v in cols.items():
            sets.append(f"{k} = ?")
            vals.append(v)
        vals.append(email_id)
        with _DB_LOCK:
            conn = _get_connection(target_db)
            try:
                with conn:
                    conn.execute(f"UPDATE email_messages SET {', '.join(sets)} WHERE email_id = ?", vals)
            finally:
                conn.close()
        sync_campaign_counters(campaign_id, db_path=target_db)

    # Pre-send Guard 1: Provider must be configured
    if not provider.is_configured():
        _finalize(
            "failed",
            dispatch_phase="provider_unconfigured",
            last_error="Email provider credentials are not configured.",
        )
        record_email_event(
            "send_failed_permanent",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"reason": "provider_not_configured"},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "failed", "reason": "provider_not_configured"}

    # Pre-send Guard 2: Syntax validation
    syntax_ok, syntax_reason = validate_email_syntax(recipient_email)
    if not syntax_ok:
        _finalize("failed", dispatch_phase="pre_send_validation", last_error=f"Invalid email syntax: {syntax_reason}")
        record_email_event(
            "send_failed_permanent",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"reason": syntax_reason},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "failed", "reason": syntax_reason}

    # Pre-send Guard 3: Permanent suppression registry
    supp = is_email_suppressed(recipient_email, db_path=target_db)
    if supp:
        _finalize("suppressed", dispatch_phase="suppressed", last_error=f"Suppressed: {supp.get('reason')}")
        record_email_event(
            "suppressed_blocked",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"reason": supp.get("reason", "suppressed")},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "suppressed"}

    # Pre-send Guard 4: Qualification check
    qual_err = _check_lead_qualification_before_send(company_id, db_path=target_db)
    if qual_err:
        _finalize("failed", dispatch_phase="qualification_gate", last_error=qual_err)
        record_email_event(
            "send_failed_permanent",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"reason": qual_err},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "failed", "reason": qual_err}

    # Pre-send Guard 5: Duplicate-send protection
    dup_err = _check_duplicate_before_send(
        email_id=email_id,
        campaign_id=campaign_id,
        company_id=company_id,
        recipient_email=recipient_email,
        followup_step=int(claimed.get("followup_step") or 0),
        db_path=target_db,
    )
    if dup_err:
        _finalize("cancelled", dispatch_phase="duplicate_prevented", last_error=dup_err)
        record_email_event(
            "duplicate_send_prevented",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"reason": dup_err},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "cancelled", "reason": dup_err}

    # Pre-send Guard 6: Campaign still active (not paused/cancelled while claiming)
    camp_now = get_email_campaign(campaign_id, db_path=target_db)
    if not camp_now or camp_now["status"] in ("paused", "cancelled"):
        new_st = "cancelled" if (camp_now and camp_now["status"] == "cancelled") else "queued"
        _finalize(new_st, dispatch_phase="")
        return {"processed": True, "email_id": email_id, "outcome": new_st}

    # Resolve sender details & unsubscribe link
    import json
    try:
        sender_prof = json.loads(claimed.get("sender_profile_json") or "{}")
    except Exception:
        sender_prof = {}

    from_email = cfg.from_address or str(sender_prof.get("sender_email") or "")
    from_name = cfg.from_name or str(sender_prof.get("sender_name") or "")
    reply_to = str(sender_prof.get("sender_email") or from_email)
    unsub_url = f"{cfg.public_base_url}/api/email/unsubscribe/{claimed['unsubscribe_token']}"

    payload = OutboundEmailPayload(
        email_id=email_id,
        campaign_id=campaign_id,
        to_email=recipient_email,
        to_name=str(claimed.get("recipient_name") or ""),
        from_email=from_email,
        from_name=from_name,
        reply_to=reply_to,
        subject=str(claimed.get("subject") or ""),
        body_text=str(claimed.get("body_text") or ""),
        body_html=str(claimed.get("body_html") or ""),
        unsubscribe_url=unsub_url,
        idempotency_key=str(claimed.get("idempotency_key") or ""),
    )

    # Mark transmitting_smtp phase BEFORE invoking network transport for restart safety
    with _DB_LOCK:
        conn = _get_connection(target_db)
        try:
            with conn:
                conn.execute(
                    "UPDATE email_messages SET dispatch_phase = 'transmitting_smtp', updated_at = ? WHERE email_id = ?",
                    (_now_iso(), email_id),
                )
        finally:
            conn.close()

    record_email_event(
        "send_attempt",
        campaign_id=campaign_id,
        email_id=email_id,
        company_id=company_id,
        recipient_email=recipient_email,
        details={"attempt": int(claimed.get("retry_count") or 0) + 1, "provider": provider.provider_name},
        db_path=target_db,
    )

    res = provider.send_email(payload)

    if res.outcome == "accepted":
        _finalize(
            "sent",
            dispatch_phase="completed",
            provider_name=res.provider,
            provider_message_id=res.message_id,
            provider_response=res.response_text,
            last_error="",
            sent_at=now_iso,
        )
        record_email_event(
            "smtp_accepted",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"message_id": res.message_id, "smtp_code": res.smtp_code, "response": res.response_text},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "sent", "message_id": res.message_id}

    if res.outcome == "ambiguous":
        _finalize(
            "ambiguous",
            dispatch_phase="ambiguous",
            provider_name=res.provider,
            provider_message_id=res.message_id,
            provider_response=res.response_text,
            last_error=res.error_message,
        )
        record_email_event(
            "send_outcome_ambiguous",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"smtp_stage": res.smtp_stage, "error": res.error_message},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "ambiguous", "error": res.error_message}

    if res.outcome == "transient_error":
        retries_used = int(claimed.get("retry_count") or 0) + 1
        max_retries = int(claimed.get("max_retries") if claimed.get("max_retries") is not None else cfg.max_retries)
        if retries_used <= max_retries:
            backoff_sec = cfg.retry_base_seconds * (2 ** (retries_used - 1))
            next_at = time.time() + backoff_sec
            _finalize(
                "retry_scheduled",
                dispatch_phase="",
                provider_name=res.provider,
                retry_count=retries_used,
                next_attempt_at=next_at,
                last_error=res.error_message,
            )
            record_email_event(
                "retry_scheduled",
                campaign_id=campaign_id,
                email_id=email_id,
                company_id=company_id,
                recipient_email=recipient_email,
                details={
                    "retry_count": retries_used,
                    "max_retries": max_retries,
                    "backoff_seconds": round(backoff_sec, 2),
                    "error": res.error_message,
                },
                db_path=target_db,
            )
            return {"processed": True, "email_id": email_id, "outcome": "retry_scheduled", "retry_count": retries_used}

        _finalize(
            "failed",
            dispatch_phase="retries_exhausted",
            provider_name=res.provider,
            retry_count=retries_used,
            last_error=res.error_message,
        )
        record_email_event(
            "send_failed_permanent",
            campaign_id=campaign_id,
            email_id=email_id,
            company_id=company_id,
            recipient_email=recipient_email,
            details={"reason": "retries_exhausted", "retry_count": retries_used, "error": res.error_message},
            db_path=target_db,
        )
        return {"processed": True, "email_id": email_id, "outcome": "failed", "error": res.error_message}

    # Permanent failure
    _finalize(
        "failed",
        dispatch_phase=res.smtp_stage or "failed_permanent",
        provider_name=res.provider,
        last_error=res.error_message,
    )
    record_email_event(
        "send_failed_permanent",
        campaign_id=campaign_id,
        email_id=email_id,
        company_id=company_id,
        recipient_email=recipient_email,
        details={"smtp_code": res.smtp_code, "smtp_stage": res.smtp_stage, "error": res.error_message},
        db_path=target_db,
    )
    return {"processed": True, "email_id": email_id, "outcome": "failed", "error": res.error_message}
