"""Lead selection, email syntax/provenance checks, and outreach eligibility assessment."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.config import DATABASE_PATH
from app.services.persistence import _DB_LOCK, _get_connection, init_db

from .email_suppression import is_email_suppressed, normalize_email

STRICT_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._%+-]{0,62}[A-Za-z0-9])?@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.[A-Za-z]{2,24}$"
)

PLACEHOLDER_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "example.in",
    "domain.com",
    "yourdomain.com",
    "test.com",
    "localhost",
    "sentry.io",
    "wixpress.com",
    "wordpress.org",
    "schema.org",
}

NON_OUTREACH_PREFIXES = {
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "mailer-daemon",
    "postmaster",
    "bounce",
}

ASSET_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".ico", ".css", ".js", ".pdf",
}


def validate_email_syntax(email: str) -> tuple[bool, str]:
    """Validate email syntax strictly. Note: syntax validity never guarantees mailbox deliverability."""
    clean = normalize_email(email)
    if not clean:
        return False, "missing_email"
    if any(ch.isspace() for ch in clean) or ".." in clean:
        return False, "malformed_email"
    if not STRICT_EMAIL_RE.fullmatch(clean):
        return False, "malformed_email"
    if any(clean.endswith(ext) for ext in ASSET_EXTENSIONS):
        return False, "malformed_email"
    local_part, domain_part = clean.split("@", 1)
    if local_part in NON_OUTREACH_PREFIXES:
        return False, "non_outreach_mailbox"
    if any(domain_part == dom or domain_part.endswith("." + dom) for dom in PLACEHOLDER_EMAIL_DOMAINS):
        return False, "placeholder_email_domain"
    return True, "syntax_valid_deliverability_unverified"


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


def _get_email_evidence_records(
    company_id: str,
    email: str,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return company_evidence rows supporting the company's email address."""
    clean_email = normalize_email(email)
    if not company_id or not clean_email:
        return []
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                """
                SELECT * FROM company_evidence
                WHERE company_id = ?
                ORDER BY evidence_id ASC
                """,
                (company_id,),
            ).fetchall()
        finally:
            conn.close()

    matched: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        fname = (d.get("field_name") or "").strip().lower()
        fval = (d.get("field_value") or "").strip().lower()
        excerpt = (d.get("evidence_excerpt") or "").strip().lower()
        src = (d.get("source_url") or "").strip()
        if not src:
            continue
        if fname == "email" and (not fval or fval == clean_email):
            matched.append(d)
        elif fval == clean_email or clean_email in excerpt:
            matched.append(d)
    return matched


def _check_duplicate_outreach(
    company_id: str,
    recipient_email: str,
    email_campaign_id: str = "",
    cooldown_days: int = 30,
    db_path: str = DATABASE_PATH,
) -> Optional[str]:
    """Return reason string if recipient or company was already contacted in this campaign or within cooldown."""
    clean_email = normalize_email(recipient_email)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            if email_campaign_id:
                row = conn.execute(
                    """
                    SELECT email_id, email_status FROM email_messages
                    WHERE campaign_id = ?
                      AND (company_id = ? OR LOWER(recipient_email) = ?)
                      AND email_status NOT IN ('rejected', 'cancelled')
                    LIMIT 1
                    """,
                    (email_campaign_id, company_id, clean_email),
                ).fetchone()
                if row:
                    return f"duplicate_in_campaign:{row['email_id']} ({row['email_status']})"

            if cooldown_days > 0:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=cooldown_days)).isoformat()
                row = conn.execute(
                    """
                    SELECT email_id, campaign_id, email_status, COALESCE(NULLIF(sent_at, ''), updated_at) AS ts
                    FROM email_messages
                    WHERE (LOWER(recipient_email) = ? OR company_id = ?)
                      AND email_status IN ('sent', 'queued', 'sending', 'retry_scheduled', 'ambiguous')
                      AND COALESCE(NULLIF(sent_at, ''), updated_at) >= ?
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """,
                    (clean_email, company_id, cutoff),
                ).fetchone()
                if row:
                    return f"duplicate_recent_outreach:{row['email_id']} (campaign={row['campaign_id']}, status={row['email_status']})"
        finally:
            conn.close()
    return None


def assess_company_eligibility(
    company: dict[str, Any],
    *,
    filters: Optional[dict[str, Any]] = None,
    email_campaign_id: str = "",
    cooldown_days: int = 30,
    seen_emails: Optional[set[str]] = None,
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Assess whether a company lead from `companies` is eligible for personalized email outreach."""
    cfg = dict(filters or {})
    company_id = str(company.get("company_id") or "").strip()
    email = normalize_email(company.get("email") or "")
    reasons: list[str] = []

    # 1. Syntax & existence
    syntax_ok, syntax_reason = validate_email_syntax(email)
    if not syntax_ok:
        reasons.append(syntax_reason)

    # 2. Email extraction evidence check
    ev_rows = _get_email_evidence_records(company_id, email, db_path=db_path) if (company_id and syntax_ok) else []
    require_ev = bool(cfg.get("require_email_evidence", True))
    if syntax_ok and require_ev and not ev_rows:
        reasons.append("missing_email_evidence")

    # 3. Suppression check
    if syntax_ok and is_email_suppressed(email, db_path=db_path):
        reasons.append("suppressed_recipient")

    # 4. Duplicate recipient check (batch-level and historical DB-level)
    if syntax_ok and seen_emails is not None and email in seen_emails:
        reasons.append("duplicate_recipient_in_batch")
    if syntax_ok and company_id:
        dup_reason = _check_duplicate_outreach(
            company_id=company_id,
            recipient_email=email,
            email_campaign_id=email_campaign_id,
            cooldown_days=cooldown_days,
            db_path=db_path,
        )
        if dup_reason:
            reasons.append(dup_reason)

    # 5. Business qualification criteria checks
    ver_status = (company.get("verification_status") or "").strip().lower()
    if cfg.get("require_verified_lead", True) and ver_status == "unverified":
        reasons.append("unqualified_lead:verification_unverified")

    cde_tier = (company.get("cde_tier") or "").strip().upper()
    prio_band = (company.get("priority_band") or "").strip().upper()
    if cfg.get("exclude_not_qualified", True):
        if cde_tier == "NOT_QUALIFIED" or prio_band in {"REJECTED", "RESEARCH_FAILED"}:
            reasons.append(f"unqualified_lead:{cde_tier or prio_band}")

    min_lq = int(cfg.get("min_lead_quality_score") or 0)
    lq_score = int(company.get("lead_quality_score") or 0)
    if min_lq > 0 and lq_score < min_lq:
        reasons.append(f"below_min_lead_quality_score:{lq_score}<{min_lq}")

    require_cde = bool(cfg.get("require_cde", False))
    cde_status = (company.get("bda_status") or "").strip().upper()
    cde_score = float(company.get("cde_score") or 0.0)
    if require_cde and cde_status != "COMPLETED":
        reasons.append("cde_research_required")

    min_cde = float(cfg.get("min_cde_score") or 0.0)
    if min_cde > 0 and cde_score < min_cde:
        reasons.append(f"below_min_cde_score:{cde_score}<{min_cde}")

    allowed_tiers = [str(t).strip().upper() for t in (cfg.get("allowed_cde_tiers") or []) if str(t).strip()]
    if allowed_tiers and cde_tier not in allowed_tiers:
        reasons.append(f"cde_tier_excluded:{cde_tier or 'NONE'}")

    allowed_bands = [str(b).strip().upper() for b in (cfg.get("allowed_priority_bands") or []) if str(b).strip()]
    if allowed_bands and prio_band not in allowed_bands:
        reasons.append(f"priority_band_excluded:{prio_band or 'NONE'}")

    min_prio = float(cfg.get("min_unified_priority") or 0.0)
    prio_score = float(company.get("unified_priority_score") or 0.0)
    if min_prio > 0 and prio_score < min_prio:
        reasons.append(f"below_min_unified_priority:{prio_score}<{min_prio}")

    city_filter = (cfg.get("city") or "").strip().lower()
    if city_filter and (company.get("city") or "").strip().lower() != city_filter:
        reasons.append("city_mismatch")

    ind_filter = (cfg.get("industry") or "").strip().lower()
    comp_ind = f"{company.get('industry_category', '')} {company.get('industry_subcategory', '')}".lower()
    if ind_filter and ind_filter not in comp_ind:
        reasons.append("industry_mismatch")

    size_filter = (cfg.get("company_size") or "").strip().lower()
    if size_filter and size_filter not in (company.get("company_size") or "").strip().lower():
        reasons.append("company_size_mismatch")

    eligible = len(reasons) == 0
    if eligible and seen_emails is not None and email:
        seen_emails.add(email)

    return {
        "eligible": eligible,
        "reasons": reasons,
        "company_id": company_id,
        "company_name": company.get("company_name", ""),
        "email": email,
        "syntax_status": syntax_reason,
        "deliverability_note": "Syntax valid; mailbox deliverability is not verified by syntax check alone." if syntax_ok else "",
        "email_evidence_count": len(ev_rows),
        "email_evidence": ev_rows,
    }


def query_leads_for_outreach(
    *,
    filters: Optional[dict[str, Any]] = None,
    company_ids: Optional[list[str]] = None,
    email_campaign_id: str = "",
    cooldown_days: int = 30,
    include_ineligible: bool = False,
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    """Query `companies` joined with `campaign_companies`, evaluate eligibility, and return candidates."""
    init_db(db_path)
    cfg = dict(filters or {})
    clean_camp = (cfg.get("source_scrape_campaign_id") or "").strip()
    clean_city = (cfg.get("city") or "").strip()
    clean_ind = (cfg.get("industry") or "").strip()
    clean_tenant = (cfg.get("tenant_id") or "").strip()
    limit = max(1, min(2000, int(cfg.get("limit") or 100)))

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            params: list[Any] = []
            if clean_camp:
                query = (
                    "SELECT c.* FROM companies c "
                    "INNER JOIN campaign_companies cc ON c.company_id = cc.company_id "
                    "WHERE cc.campaign_id = ?"
                )
                params.append(clean_camp)
                alias = "c."
            else:
                query = "SELECT * FROM companies WHERE 1=1"
                alias = ""

            if company_ids:
                clean_ids = [cid.strip() for cid in company_ids if cid and cid.strip()]
                if clean_ids:
                    placeholders = ",".join("?" for _ in clean_ids)
                    query += f" AND {alias}company_id IN ({placeholders})"
                    params.extend(clean_ids)

            if clean_city:
                query += f" AND LOWER({alias}city) = LOWER(?)"
                params.append(clean_city)
            if clean_ind:
                query += f" AND (LOWER({alias}industry_category) LIKE ? OR LOWER({alias}industry_subcategory) LIKE ?)"
                pat = f"%{clean_ind.lower()}%"
                params.extend([pat, pat])
            if clean_tenant:
                query += f" AND COALESCE({alias}tenant_id, 'default') = ?"
                params.append(clean_tenant)

            query += (
                f" ORDER BY COALESCE({alias}unified_priority_score, 0) DESC, "
                f"{alias}lead_quality_score DESC, ({alias}email != '') DESC, {alias}updated_at DESC LIMIT ?"
            )
            params.append(limit)
            rows = conn.execute(query, params).fetchall()
        finally:
            conn.close()

    seen_emails: set[str] = set()
    eligible_leads: list[dict[str, Any]] = []
    ineligible_leads: list[dict[str, Any]] = []

    for r in rows:
        comp = dict(r)
        comp["services"] = _parse_services(comp.get("services"))
        assessment = assess_company_eligibility(
            comp,
            filters=cfg,
            email_campaign_id=email_campaign_id,
            cooldown_days=cooldown_days,
            seen_emails=seen_emails,
            db_path=db_path,
        )
        enriched = {**comp, "eligibility": assessment}
        if assessment["eligible"]:
            eligible_leads.append(enriched)
        elif include_ineligible:
            ineligible_leads.append(enriched)
        else:
            ineligible_leads.append({
                "company_id": comp.get("company_id", ""),
                "company_name": comp.get("company_name", ""),
                "email": comp.get("email", ""),
                "eligibility": assessment,
            })

    return {
        "total_scanned": len(rows),
        "eligible_count": len(eligible_leads),
        "ineligible_count": len(ineligible_leads),
        "eligible_leads": eligible_leads,
        "ineligible_leads": ineligible_leads,
    }
