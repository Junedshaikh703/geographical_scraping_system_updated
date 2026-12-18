"""Permanent opt-out and email suppression management."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, init_db

from .email_tracking import record_email_event


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def is_email_suppressed(email_address: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    """Return suppression record if email_address is permanently suppressed, else None."""
    clean = normalize_email(email_address)
    if not clean:
        return None
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT * FROM email_suppressions WHERE LOWER(email_address) = ?",
                (clean,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def add_suppression(
    email_address: str,
    reason: str = "manual_opt_out",
    source: str = "system",
    company_id: str = "",
    campaign_id: str = "",
    notes: str = "",
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Permanently suppress an email address and cancel queued messages & scheduled follow-ups."""
    clean = normalize_email(email_address)
    if not clean or "@" not in clean:
        raise ValueError("A valid email address is required for suppression.")
    init_db(db_path)
    now = datetime.now(timezone.utc).isoformat()

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO email_suppressions (
                        email_address, reason, source, company_id, campaign_id, notes, suppressed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(email_address) DO UPDATE SET
                        reason = excluded.reason,
                        source = excluded.source,
                        notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE email_suppressions.notes END
                    """,
                    (clean, reason, source, company_id or "", campaign_id or "", notes or "", now),
                )
                # Cancel any queued/draft/retry_scheduled messages for this recipient
                conn.execute(
                    """
                    UPDATE email_messages
                    SET email_status = 'suppressed',
                        last_error = ?,
                        updated_at = ?
                    WHERE LOWER(recipient_email) = ?
                      AND email_status IN ('draft', 'approved', 'queued', 'retry_scheduled')
                    """,
                    (f"Suppressed ({reason})", now, clean),
                )
                # Cancel any pending follow-ups for this recipient
                conn.execute(
                    """
                    UPDATE email_followups
                    SET status = 'cancelled_opt_out',
                        cancellation_reason = ?,
                        updated_at = ?
                    WHERE LOWER(recipient_email) = ?
                      AND status IN ('scheduled', 'paused', 'ready_for_review')
                    """,
                    (f"Recipient suppressed: {reason}", now, clean),
                )
            row = conn.execute("SELECT * FROM email_suppressions WHERE LOWER(email_address) = ?", (clean,)).fetchone()
            record = dict(row) if row else {}
        finally:
            conn.close()

    record_email_event(
        event_type="opt_out_recorded",
        campaign_id=campaign_id,
        company_id=company_id,
        recipient_email=clean,
        details={"reason": reason, "source": source, "notes": notes},
        db_path=db_path,
    )
    return record


def remove_suppression(email_address: str, db_path: str = DATABASE_PATH) -> bool:
    clean = normalize_email(email_address)
    if not clean:
        return False
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute("DELETE FROM email_suppressions WHERE LOWER(email_address) = ?", (clean,))
                return cur.rowcount > 0
        finally:
            conn.close()


def list_suppressions(limit: int = 200, db_path: str = DATABASE_PATH) -> list[dict[str, Any]]:
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM email_suppressions ORDER BY suppressed_at DESC LIMIT ?",
                (max(1, min(2000, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def process_unsubscribe_token(
    token: str,
    source: str = "unsubscribe_link",
    db_path: str = DATABASE_PATH,
) -> Optional[dict[str, Any]]:
    """Resolve an unsubscribe token from an email and permanently suppress the recipient."""
    clean_tok = (token or "").strip()
    if not clean_tok:
        return None
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT email_id, campaign_id, company_id, recipient_email, recipient_company FROM email_messages WHERE unsubscribe_token = ?",
                (clean_tok,),
            ).fetchone()
        finally:
            conn.close()

    if not row:
        return None

    supp = add_suppression(
        email_address=row["recipient_email"],
        reason="unsubscribe_link",
        source=source,
        company_id=row["company_id"],
        campaign_id=row["campaign_id"],
        notes=f"Opted out via message {row['email_id']}",
        db_path=db_path,
    )
    return {
        "unsubscribed": True,
        "email_address": row["recipient_email"],
        "company_name": row["recipient_company"],
        "campaign_id": row["campaign_id"],
        "email_id": row["email_id"],
        "suppression": supp,
    }
