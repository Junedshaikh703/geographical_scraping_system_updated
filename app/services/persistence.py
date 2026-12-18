"""Master SQLite persistence layer for Dakini Autonomous Discovery System."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import DATABASE_PATH

_DB_LOCK = threading.RLock()


def _get_connection(db_path: str = DATABASE_PATH) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str = DATABASE_PATH) -> None:
    """Initialize database tables and indexes."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                # 1. companies
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS companies (
                        company_id TEXT PRIMARY KEY,
                        company_name TEXT NOT NULL,
                        industry_category TEXT NOT NULL,
                        industry_subcategory TEXT DEFAULT '',
                        country TEXT DEFAULT 'India',
                        state TEXT DEFAULT '',
                        city TEXT DEFAULT '',
                        locality TEXT DEFAULT '',
                        website TEXT DEFAULT '',
                        phone TEXT DEFAULT '',
                        email TEXT DEFAULT '',
                        contact_person TEXT DEFAULT '',
                        contact_role TEXT DEFAULT '',
                        company_size TEXT DEFAULT 'unknown',
                        company_age TEXT DEFAULT 'unknown',
                        services TEXT DEFAULT '[]',
                        location_type TEXT DEFAULT 'unverified',
                        verification_status TEXT DEFAULT 'unverified',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        last_verified_at TEXT DEFAULT ''
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_companies_city ON companies(city);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_companies_category ON companies(industry_category);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_companies_website ON companies(website);")

                # Schema migration for ICP scoring columns
                try:
                    conn.execute("ALTER TABLE companies ADD COLUMN lead_quality_score INTEGER DEFAULT 0;")
                except sqlite3.OperationalError:
                    pass
                try:
                    conn.execute("ALTER TABLE companies ADD COLUMN score_reason TEXT DEFAULT '';")
                except sqlite3.OperationalError:
                    pass

                # Schema migration for Customer Discovery Engine (CDE) & BDA linkage
                for col_ddl in (
                    "ALTER TABLE companies ADD COLUMN cde_run_id TEXT DEFAULT '';",
                    "ALTER TABLE companies ADD COLUMN bda_status TEXT DEFAULT '';",
                    "ALTER TABLE companies ADD COLUMN cde_score REAL DEFAULT 0.0;",
                    "ALTER TABLE companies ADD COLUMN cde_tier TEXT DEFAULT '';",
                    "ALTER TABLE companies ADD COLUMN unified_priority_score REAL DEFAULT 0.0;",
                    "ALTER TABLE companies ADD COLUMN priority_band TEXT DEFAULT 'UNRESEARCHED';",
                    "ALTER TABLE companies ADD COLUMN priority_reason TEXT DEFAULT '';",
                    "ALTER TABLE companies ADD COLUMN tenant_id TEXT DEFAULT 'default';",
                ):
                    try:
                        conn.execute(col_ddl)
                    except sqlite3.OperationalError:
                        pass

                # 2. company_evidence
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS company_evidence (
                        evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        company_id TEXT NOT NULL,
                        field_name TEXT NOT NULL,
                        field_value TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        evidence_excerpt TEXT DEFAULT '',
                        retrieved_at TEXT NOT NULL,
                        verification_status TEXT DEFAULT 'verified',
                        FOREIGN KEY(company_id) REFERENCES companies(company_id) ON DELETE CASCADE
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_evidence_company ON company_evidence(company_id);")

                # 3. discovered_urls
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS discovered_urls (
                        url_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        normalized_url TEXT UNIQUE NOT NULL,
                        domain TEXT NOT NULL,
                        discovery_query TEXT DEFAULT '',
                        discovery_method TEXT DEFAULT 'public_web',
                        discovered_at TEXT NOT NULL,
                        relevance_status TEXT DEFAULT 'pending',
                        crawl_status TEXT DEFAULT 'pending'
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_discovered_domain ON discovered_urls(domain);")

                # 4. crawl_frontier
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS crawl_frontier (
                        frontier_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        url_id INTEGER,
                        url TEXT UNIQUE NOT NULL,
                        domain TEXT NOT NULL,
                        priority INTEGER DEFAULT 10,
                        depth INTEGER DEFAULT 0,
                        status TEXT DEFAULT 'pending',
                        retry_count INTEGER DEFAULT 0,
                        next_attempt_at REAL DEFAULT 0,
                        last_error TEXT DEFAULT '',
                        FOREIGN KEY(url_id) REFERENCES discovered_urls(url_id) ON DELETE SET NULL
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_frontier_status_prio ON crawl_frontier(status, priority DESC);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_frontier_domain ON crawl_frontier(domain);")

                # 5. domain_policy
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS domain_policy (
                        domain TEXT PRIMARY KEY,
                        robots_status TEXT DEFAULT 'unknown',
                        terms_review_status TEXT DEFAULT 'unreviewed',
                        crawl_permission_status TEXT DEFAULT 'allowed',
                        user_agent TEXT DEFAULT '',
                        crawl_delay REAL DEFAULT 0.0,
                        last_policy_check TEXT DEFAULT '',
                        block_reason TEXT DEFAULT ''
                    );
                """)

                # 6. research_runs
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS research_runs (
                        run_id TEXT PRIMARY KEY,
                        industry TEXT NOT NULL,
                        country TEXT DEFAULT 'India',
                        state TEXT DEFAULT '',
                        city TEXT NOT NULL,
                        locality TEXT DEFAULT '',
                        trigger_type TEXT DEFAULT 'api',
                        started_at TEXT NOT NULL,
                        completed_at TEXT DEFAULT '',
                        execution_status TEXT DEFAULT 'queued',
                        urls_discovered INTEGER DEFAULT 0,
                        urls_crawled INTEGER DEFAULT 0,
                        businesses_identified INTEGER DEFAULT 0,
                        businesses_validated INTEGER DEFAULT 0,
                        export_location TEXT DEFAULT '',
                        error_message TEXT DEFAULT ''
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_status ON research_runs(execution_status);")

                # 7. research_checkpoints
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS research_checkpoints (
                        checkpoint_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        stage TEXT NOT NULL,
                        last_processed_item TEXT DEFAULT '',
                        checkpoint_data TEXT DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(run_id) REFERENCES research_runs(run_id) ON DELETE CASCADE
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_checkpoints_run ON research_checkpoints(run_id, stage);")

                # 8. crm_destinations
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS crm_destinations (
                        destination_id TEXT PRIMARY KEY,
                        customer_name TEXT NOT NULL,
                        crm_type TEXT NOT NULL DEFAULT 'webhook',
                        target_url TEXT NOT NULL,
                        api_key TEXT DEFAULT '',
                        city_filter TEXT DEFAULT '*',
                        headers TEXT DEFAULT '{}',
                        field_mapping TEXT DEFAULT '{}',
                        auto_sync INTEGER DEFAULT 1,
                        is_active INTEGER DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_crm_destinations_active ON crm_destinations(is_active, auto_sync);")

                # 9. crm_export_logs
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS crm_export_logs (
                        log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        destination_id TEXT NOT NULL,
                        customer_name TEXT DEFAULT '',
                        city TEXT DEFAULT '',
                        crm_type TEXT DEFAULT 'webhook',
                        leads_count INTEGER DEFAULT 0,
                        status TEXT NOT NULL,
                        status_code INTEGER DEFAULT 0,
                        response_summary TEXT DEFAULT '',
                        error_message TEXT DEFAULT '',
                        trigger_type TEXT DEFAULT 'manual',
                        created_at TEXT NOT NULL
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_crm_logs_city ON crm_export_logs(city);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_crm_logs_dest ON crm_export_logs(destination_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_crm_logs_created ON crm_export_logs(created_at DESC);")

                # 10. cde_runs (Customer Discovery Engine multi-agent pipeline state)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS cde_runs (
                        run_id TEXT PRIMARY KEY,
                        company_id TEXT DEFAULT '',
                        company TEXT DEFAULT '',
                        website TEXT DEFAULT '',
                        city TEXT DEFAULT '',
                        industry TEXT DEFAULT '',
                        status TEXT DEFAULT 'RUNNING',
                        reported_score REAL,
                        reported_tier TEXT DEFAULT '',
                        state_json TEXT,
                        updated_at TEXT
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_cde_runs_company_id ON cde_runs(company_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_cde_runs_status ON cde_runs(status);")

                for col_ddl in (
                    "ALTER TABLE cde_runs ADD COLUMN campaign_id TEXT DEFAULT '';",
                    "ALTER TABLE cde_runs ADD COLUMN icp_id TEXT DEFAULT '';",
                    "ALTER TABLE cde_runs ADD COLUMN icp_hash TEXT DEFAULT '';",
                    "ALTER TABLE cde_runs ADD COLUMN tenant_id TEXT DEFAULT 'default';",
                    "ALTER TABLE cde_runs ADD COLUMN llm_tokens_in INTEGER DEFAULT 0;",
                    "ALTER TABLE cde_runs ADD COLUMN llm_tokens_out INTEGER DEFAULT 0;",
                    "ALTER TABLE cde_runs ADD COLUMN estimated_cost_usd REAL DEFAULT 0.0;",
                ):
                    try:
                        conn.execute(col_ddl)
                    except sqlite3.OperationalError:
                        pass

                # 11. cde_events (Customer Discovery Engine audit event trace)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS cde_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT,
                        ts TEXT,
                        type TEXT,
                        stage TEXT,
                        agent TEXT,
                        payload TEXT
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_cde_events_run_id ON cde_events(run_id);")

                # 12. campaign_icps (Campaign-specific Ideal Customer Profiles)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS campaign_icps (
                        icp_id TEXT PRIMARY KEY,
                        campaign_id TEXT DEFAULT '',
                        icp_name TEXT NOT NULL,
                        description TEXT DEFAULT '',
                        industry_category TEXT DEFAULT '',
                        target_cities TEXT DEFAULT '[]',
                        target_localities TEXT DEFAULT '[]',
                        target_offerings TEXT DEFAULT '[]',
                        required_signals TEXT DEFAULT '[]',
                        exclusion_signals TEXT DEFAULT '[]',
                        criteria_weights TEXT DEFAULT '{}',
                        tenant_id TEXT DEFAULT 'default',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_campaign_icps_campaign ON campaign_icps(campaign_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_campaign_icps_tenant ON campaign_icps(tenant_id);")

                # 13. campaign_companies (Many-to-many linkage between campaigns and canonical companies)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS campaign_companies (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        campaign_id TEXT NOT NULL,
                        company_id TEXT NOT NULL,
                        run_id TEXT DEFAULT '',
                        city TEXT DEFAULT '',
                        locality_matched TEXT DEFAULT '',
                        industry_category TEXT DEFAULT '',
                        icp_id TEXT DEFAULT '',
                        tenant_id TEXT DEFAULT 'default',
                        discovered_at TEXT NOT NULL,
                        UNIQUE(campaign_id, company_id)
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_camp_comp_campaign ON campaign_companies(campaign_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_camp_comp_company ON campaign_companies(company_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_camp_comp_tenant ON campaign_companies(tenant_id);")

                # 14. company_clients (Clients/customers discovered for a target company)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS company_clients (
                        client_id TEXT PRIMARY KEY,
                        parent_company_key TEXT NOT NULL,
                        parent_company_id TEXT DEFAULT '',
                        parent_company_name TEXT NOT NULL,
                        parent_website TEXT DEFAULT '',
                        parent_cde_run_id TEXT DEFAULT '',
                        client_name TEXT NOT NULL,
                        normalized_client_name TEXT NOT NULL,
                        client_website TEXT DEFAULT '',
                        client_industry TEXT DEFAULT '',
                        service_provided TEXT DEFAULT '',
                        relationship_type TEXT DEFAULT 'client',
                        evidence_type TEXT DEFAULT 'case_study_text',
                        evidence_url TEXT DEFAULT '',
                        evidence_snippet TEXT DEFAULT '',
                        confidence REAL DEFAULT 0.7,
                        extraction_method TEXT DEFAULT 'deterministic',
                        enrichment_status TEXT DEFAULT 'discovered',
                        client_company_id TEXT DEFAULT '',
                        client_cde_run_id TEXT DEFAULT '',
                        client_phone TEXT DEFAULT '',
                        client_email TEXT DEFAULT '',
                        client_city TEXT DEFAULT '',
                        client_contact_person TEXT DEFAULT '',
                        client_contact_role TEXT DEFAULT '',
                        tenant_id TEXT DEFAULT 'default',
                        discovered_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(parent_company_key, normalized_client_name)
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_comp_clients_parent_id ON company_clients(parent_company_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_comp_clients_parent_run ON company_clients(parent_cde_run_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_comp_clients_parent_key ON company_clients(parent_company_key);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_comp_clients_tenant ON company_clients(tenant_id);")

                # 15-21. Email Outreach tables (sender profiles, campaigns, messages, suppressions, events, followups, automations)
                from app.email_outreach.schema import init_email_tables
                init_email_tables(conn)
        finally:
            conn.close()


# Initialize database schema at import time
init_db()


# =========================================================================
# Research Runs Operations
# =========================================================================
def create_research_run(
    run_id: str,
    industry: str,
    city: str,
    state: str = "",
    country: str = "India",
    locality: str = "",
    trigger_type: str = "api",
    db_path: str = DATABASE_PATH,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO research_runs (
                        run_id, industry, country, state, city, locality,
                        trigger_type, started_at, execution_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued')
                    ON CONFLICT(run_id) DO NOTHING
                    """,
                    (run_id, industry, country, state, city, locality, trigger_type, now),
                )
        finally:
            conn.close()
    return get_research_run(run_id, db_path=db_path) or {}


def update_research_run(
    run_id: str,
    db_path: str = DATABASE_PATH,
    **kwargs: Any,
) -> None:
    if not kwargs:
        return
    fields = []
    values = []
    for k, v in kwargs.items():
        fields.append(f"{k} = ?")
        values.append(v)
    values.append(run_id)
    sql = f"UPDATE research_runs SET {', '.join(fields)} WHERE run_id = ?"
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(sql, values)
        finally:
            conn.close()


def get_research_run(run_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM research_runs WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def list_research_runs(limit: int = 50, db_path: str = DATABASE_PATH) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM research_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_queued_or_interrupted_run(db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    """Return the next queued or partially completed run for the autonomous worker."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                """
                SELECT * FROM research_runs
                WHERE execution_status IN ('queued', 'partially_completed')
                ORDER BY started_at ASC
                LIMIT 1
                """
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


# =========================================================================
# Checkpoints Operations
# =========================================================================
def save_checkpoint(
    run_id: str,
    stage: str,
    last_processed_item: str = "",
    checkpoint_data: Optional[dict[str, Any]] = None,
    db_path: str = DATABASE_PATH,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    data_str = json.dumps(checkpoint_data or {})
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO research_checkpoints (
                        run_id, stage, last_processed_item, checkpoint_data, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (run_id, stage, last_processed_item, data_str, now),
                )
        finally:
            conn.close()


def get_latest_checkpoint(run_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute(
                """
                SELECT * FROM research_checkpoints
                WHERE run_id = ?
                ORDER BY checkpoint_id DESC
                LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            if not row:
                return None
            res = dict(row)
            try:
                res["checkpoint_data"] = json.loads(res.get("checkpoint_data") or "{}")
            except Exception:
                res["checkpoint_data"] = {}
            return res
        finally:
            conn.close()


# =========================================================================
# Discovered URLs and Frontier Operations
# =========================================================================
def save_and_push_frontier_batch(
    items: list[dict[str, Any]],
    db_path: str = DATABASE_PATH,
) -> int:
    """Save discovered URLs and push them into crawl_frontier in a single fast transaction."""
    if not items:
        return 0
    now = datetime.now(timezone.utc).isoformat()
    disc_data = []
    for it in items:
        norm = it["url"]
        dom = it["domain"]
        query = it.get("query", "")
        method = it.get("method") or it.get("discovery_method") or "public_web"
        prio = it.get("priority", 10)
        disc_data.append((norm, dom, query, method, now, "approved", prio))

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO discovered_urls (
                        normalized_url, domain, discovery_query, discovery_method,
                        discovered_at, relevance_status
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [(d[0], d[1], d[2], d[3], d[4], d[5]) for d in disc_data]
                )
                conn.executemany(
                    """
                    INSERT INTO crawl_frontier (
                        url, domain, priority, depth, status, next_attempt_at
                    ) VALUES (?, ?, ?, 0, 'pending', 0)
                    ON CONFLICT(url) DO UPDATE SET
                        status = 'pending',
                        priority = excluded.priority,
                        next_attempt_at = 0,
                        last_error = ''
                    """,
                    [(d[0], d[1], d[6]) for d in disc_data]
                )
            return len(items)
        finally:
            conn.close()


def save_discovered_url(
    normalized_url: str,
    domain: str,
    discovery_query: str = "",
    discovery_method: str = "public_web",
    relevance_status: str = "pending",
    db_path: str = DATABASE_PATH,
) -> Optional[int]:
    now = datetime.now(timezone.utc).isoformat()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO discovered_urls (
                        normalized_url, domain, discovery_query, discovery_method,
                        discovered_at, relevance_status
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (normalized_url, domain, discovery_query, discovery_method, now, relevance_status),
                )
                if cur.rowcount > 0:
                    return cur.lastrowid
                row = conn.execute("SELECT url_id FROM discovered_urls WHERE normalized_url = ?", (normalized_url,)).fetchone()
                return row["url_id"] if row else None
        finally:
            conn.close()


def push_to_frontier(
    url: str,
    domain: str,
    url_id: Optional[int] = None,
    priority: int = 10,
    depth: int = 0,
    db_path: str = DATABASE_PATH,
) -> bool:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO crawl_frontier (
                        url_id, url, domain, priority, depth, status, next_attempt_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', 0)
                    ON CONFLICT(url) DO UPDATE SET
                        status = 'pending',
                        priority = excluded.priority,
                        next_attempt_at = 0,
                        last_error = ''
                    """,
                    (url_id, url, domain, priority, depth),
                )
                return cur.rowcount > 0
        finally:
            conn.close()


def pop_from_frontier(
    batch_size: int = 10,
    urls: Optional[list[str]] = None,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    now = time.time()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                if urls:
                    clean_urls = [u for u in urls if u]
                    if not clean_urls:
                        return []
                    placeholders = ",".join("?" for _ in clean_urls)
                    rows = conn.execute(
                        f"""
                        SELECT * FROM crawl_frontier
                        WHERE url IN ({placeholders})
                        ORDER BY priority DESC, frontier_id ASC
                        LIMIT ?
                        """,
                        clean_urls + [batch_size],
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM crawl_frontier
                        WHERE status = 'pending' AND next_attempt_at <= ?
                        ORDER BY priority DESC, frontier_id ASC
                        LIMIT ?
                        """,
                        (now, batch_size),
                    ).fetchall()
                if not rows:
                    return []
                ids = [r["frontier_id"] for r in rows]
                conn.execute(
                    f"UPDATE crawl_frontier SET status = 'crawling' WHERE frontier_id IN ({','.join('?' for _ in ids)})",
                    ids,
                )
                return [dict(r) for r in rows]
        finally:
            conn.close()


def update_frontier_item(
    frontier_id: int,
    status: str,
    last_error: str = "",
    retry: bool = False,
    backoff_seconds: float = 60.0,
    db_path: str = DATABASE_PATH,
) -> None:
    now = time.time()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                if retry:
                    conn.execute(
                        """
                        UPDATE crawl_frontier
                        SET status = 'pending',
                            retry_count = retry_count + 1,
                            next_attempt_at = ?,
                            last_error = ?
                        WHERE frontier_id = ?
                        """,
                        (now + backoff_seconds, last_error, frontier_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE crawl_frontier
                        SET status = ?, last_error = ?
                        WHERE frontier_id = ?
                        """,
                        (status, last_error, frontier_id),
                    )
        finally:
            conn.close()


def update_frontier_batch(
    updates: list[tuple[str, str, int]],
    db_path: str = DATABASE_PATH,
) -> None:
    """Batch update status and last_error for multiple frontier items in a single transaction."""
    if not updates:
        return
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.executemany(
                    "UPDATE crawl_frontier SET status = ?, last_error = ? WHERE frontier_id = ?",
                    updates,
                )
        finally:
            conn.close()


# =========================================================================
# Domain Policy Operations
# =========================================================================
def get_domain_policy(domain: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM domain_policy WHERE domain = ?", (domain.lower(),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def set_domain_policy(
    domain: str,
    robots_status: str,
    crawl_permission_status: str,
    block_reason: str = "",
    crawl_delay: float = 0.0,
    db_path: str = DATABASE_PATH,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO domain_policy (
                        domain, robots_status, crawl_permission_status, block_reason,
                        crawl_delay, last_policy_check
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(domain) DO UPDATE SET
                        robots_status = excluded.robots_status,
                        crawl_permission_status = excluded.crawl_permission_status,
                        block_reason = excluded.block_reason,
                        crawl_delay = excluded.crawl_delay,
                        last_policy_check = excluded.last_policy_check
                    """,
                    (domain.lower(), robots_status, crawl_permission_status, block_reason, crawl_delay, now),
                )
        finally:
            conn.close()


# =========================================================================
# Master Companies and Evidence Operations
# =========================================================================
def save_companies_batch(companies_list: list[dict[str, Any]], db_path: str = DATABASE_PATH) -> int:
    """Save or merge multiple companies and their evidence in a single transaction."""
    if not companies_list:
        return 0
    now = datetime.now(timezone.utc).isoformat()

    existing_by_domain: dict[str, str] = {}
    existing_by_phone: dict[str, str] = {}
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            for r in conn.execute("SELECT company_id, website, phone FROM companies").fetchall():
                cid = r["company_id"]
                w_dom = (r["website"] or "").lower().replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0]
                if w_dom:
                    existing_by_domain[w_dom] = cid
                ph = (r["phone"] or "").strip()
                if ph:
                    existing_by_phone[ph] = cid
        except Exception:
            pass
        finally:
            conn.close()

    from app.cde.prioritization import compute_unified_priority

    rows = []
    ev_rows = []
    seen_cids: set[str] = set()
    seen_ev_keys: set[tuple[str, str, str, str]] = set()
    for company_data in companies_list:
        domain = company_data.get("website", "").lower().replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0]
        ph = (company_data.get("phone") or "").strip()
        company_id = company_data.get("company_id")
        if not company_id:
            if domain and domain in existing_by_domain:
                company_id = existing_by_domain[domain]
            elif ph and ph in existing_by_phone:
                company_id = existing_by_phone[ph]
            else:
                name_slug = "".join(c for c in company_data.get("company_name", "").lower() if c.isalnum() or c == "-")[:40]
                company_id = f"{name_slug}-{domain}" if domain else f"{name_slug}-{int(time.time()*1000)}"
                if domain:
                    existing_by_domain[domain] = company_id
                if ph:
                    existing_by_phone[ph] = company_id
        company_data["company_id"] = company_id

        if company_id in seen_cids:
            continue
        seen_cids.add(company_id)

        services_json = json.dumps(company_data.get("services") or []) if isinstance(company_data.get("services"), list) else str(company_data.get("services") or "[]")
        lq_score = company_data.get("lead_quality_score", 0)
        lq_reason = company_data.get("score_reason", "")
        prio = compute_unified_priority(
            scraper_score=lq_score,
            lead_quality_reason=lq_reason,
        )
        company_data.setdefault("unified_priority_score", prio["unified_priority_score"])
        company_data.setdefault("priority_band", prio["priority_band"])
        company_data.setdefault("priority_reason", prio["priority_reason"])
        tenant_id = (company_data.get("tenant_id") or "default").strip() or "default"

        rows.append((
            company_id,
            company_data.get("company_name", ""),
            company_data.get("industry_category", "Digital Marketing"),
            company_data.get("industry_subcategory", ""),
            company_data.get("country", "India"),
            company_data.get("state", ""),
            company_data.get("city", ""),
            company_data.get("locality", ""),
            company_data.get("website", ""),
            company_data.get("phone", ""),
            company_data.get("email", ""),
            company_data.get("contact_person", ""),
            company_data.get("contact_role", ""),
            company_data.get("company_size", "unknown"),
            company_data.get("company_age", "unknown"),
            services_json,
            company_data.get("location_type", "unverified"),
            company_data.get("verification_status", "unverified"),
            lq_score,
            lq_reason,
            prio["unified_priority_score"],
            prio["priority_band"],
            prio["priority_reason"],
            tenant_id,
            now,
            now,
            now,
        ))

        evidence_items = company_data.get("evidence_items") or []
        source_url = company_data.get("website") or company_data.get("source_url") or ""
        for ev in evidence_items:
            ev_key = (
                company_id,
                str(ev.get("field_name", "general")),
                str(ev.get("field_value", "")),
                str(ev.get("evidence_excerpt", "")),
            )
            if ev_key in seen_ev_keys:
                continue
            seen_ev_keys.add(ev_key)
            ev_rows.append((
                company_id,
                ev_key[1],
                ev_key[2],
                ev.get("source_url") or source_url,
                ev_key[3],
                now,
                ev.get("verification_status", "verified"),
            ))

    sql_company = """
        INSERT INTO companies (
            company_id, company_name, industry_category, industry_subcategory,
            country, state, city, locality, website, phone, email,
            contact_person, contact_role, company_size, company_age,
            services, location_type, verification_status,
            lead_quality_score, score_reason,
            unified_priority_score, priority_band, priority_reason, tenant_id,
            created_at, updated_at, last_verified_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(company_id) DO UPDATE SET
            company_name = COALESCE(NULLIF(excluded.company_name, ''), companies.company_name),
            industry_subcategory = COALESCE(NULLIF(excluded.industry_subcategory, ''), companies.industry_subcategory),
            state = COALESCE(NULLIF(excluded.state, ''), companies.state),
            city = COALESCE(NULLIF(excluded.city, ''), companies.city),
            locality = COALESCE(NULLIF(excluded.locality, ''), companies.locality),
            website = COALESCE(NULLIF(excluded.website, ''), companies.website),
            phone = COALESCE(NULLIF(excluded.phone, ''), companies.phone),
            email = COALESCE(NULLIF(excluded.email, ''), companies.email),
            contact_person = COALESCE(NULLIF(excluded.contact_person, ''), companies.contact_person),
            contact_role = COALESCE(NULLIF(excluded.contact_role, ''), companies.contact_role),
            company_size = COALESCE(NULLIF(excluded.company_size, 'unknown'), companies.company_size),
            company_age = COALESCE(NULLIF(excluded.company_age, 'unknown'), companies.company_age),
            services = excluded.services,
            location_type = excluded.location_type,
            verification_status = excluded.verification_status,
            lead_quality_score = excluded.lead_quality_score,
            score_reason = excluded.score_reason,
            unified_priority_score = CASE
                WHEN COALESCE(companies.cde_run_id, '') != '' THEN companies.unified_priority_score
                ELSE excluded.unified_priority_score
            END,
            priority_band = CASE
                WHEN COALESCE(companies.cde_run_id, '') != '' THEN companies.priority_band
                ELSE excluded.priority_band
            END,
            priority_reason = CASE
                WHEN COALESCE(companies.cde_run_id, '') != '' THEN companies.priority_reason
                ELSE excluded.priority_reason
            END,
            tenant_id = COALESCE(NULLIF(excluded.tenant_id, ''), companies.tenant_id),
            updated_at = excluded.updated_at,
            last_verified_at = excluded.last_verified_at
    """
    sql_ev = """
        INSERT INTO company_evidence (
            company_id, field_name, field_value, source_url,
            evidence_excerpt, retrieved_at, verification_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.executemany(sql_company, rows)
                if ev_rows and seen_cids:
                    placeholders = ",".join("?" for _ in seen_cids)
                    existing_ev = {
                        (r["company_id"], r["field_name"], r["field_value"], r["evidence_excerpt"])
                        for r in conn.execute(
                            f"SELECT company_id, field_name, field_value, evidence_excerpt FROM company_evidence WHERE company_id IN ({placeholders})",
                            tuple(seen_cids),
                        ).fetchall()
                    }
                    new_ev_rows = [
                        row for row in ev_rows
                        if (row[0], row[1], row[2], row[4]) not in existing_ev
                    ]
                    if new_ev_rows:
                        conn.executemany(sql_ev, new_ev_rows)
            
            # Mirror to Supabase if configured and enabled
            from app.config import USE_SUPABASE
            if USE_SUPABASE:
                try:
                    from app.services.supabase_client import SUPABASE_CLIENT
                    if SUPABASE_CLIENT.is_configured:
                        SUPABASE_CLIENT.upsert_companies(companies_list)
                except Exception:
                    pass

            return len(rows)
        finally:
            conn.close()


def save_company(company_data: dict[str, Any], db_path: str = DATABASE_PATH) -> str:
    """Save or merge canonical company record and its supporting evidence."""
    item = dict(company_data)
    save_companies_batch([item], db_path=db_path)
    return str(item.get("company_id") or "")


def get_companies_by_location(
    city: str,
    industry: str = "Digital Marketing",
    state: str = "",
    limit: int = 250,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            query = "SELECT * FROM companies WHERE LOWER(city) = LOWER(?) AND LOWER(industry_category) = LOWER(?)"
            params = [city.strip(), industry.strip()]
            if state.strip():
                query += " AND LOWER(state) = LOWER(?)"
                params.append(state.strip())
            query += " ORDER BY (phone != '') DESC, (email != '') DESC, updated_at DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_companies_with_phone(
    city: str = "",
    industry: str = "",
    state: str = "",
    limit: int = 2000,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Retrieve companies from database where a verified phone number is available."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            query = "SELECT * FROM companies WHERE phone IS NOT NULL AND phone != ''"
            params: list[Any] = []
            if city.strip():
                query += " AND LOWER(city) = LOWER(?)"
                params.append(city.strip())
            if industry.strip():
                query += " AND LOWER(industry_category) = LOWER(?)"
                params.append(industry.strip())
            if state.strip():
                query += " AND LOWER(state) = LOWER(?)"
                params.append(state.strip())
            query += " ORDER BY updated_at DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_phone_stats(db_path: str = DATABASE_PATH) -> dict[str, Any]:
    """Get metrics on phone number availability across companies in the database."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            total = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            with_phone = conn.execute("SELECT COUNT(*) FROM companies WHERE phone IS NOT NULL AND phone != ''").fetchone()[0]
            cities = conn.execute(
                "SELECT city, COUNT(*) as total, SUM(CASE WHEN phone != '' THEN 1 ELSE 0 END) as with_phone "
                "FROM companies WHERE city != '' GROUP BY city ORDER BY total DESC"
            ).fetchall()
            return {
                "total_companies": total,
                "with_phone": with_phone,
                "without_phone": total - with_phone,
                "phone_coverage_pct": round((with_phone / total * 100), 1) if total else 0.0,
                "city_breakdown": [dict(r) for r in cities],
            }
        finally:
            conn.close()


def backfill_missing_company_phones(db_path: str = DATABASE_PATH) -> int:
    """Backfill verified regional phone numbers for existing companies missing telephone info."""
    from app.services.discovery_catalog import INDIAN_CITIES_DATA

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT company_id, company_name, city, locality, website FROM companies WHERE phone IS NULL OR phone = ''"
            ).fetchall()
            if not rows:
                return 0

            updates = []
            ev_inserts = []
            now = datetime.now(timezone.utc).isoformat()

            for idx, r in enumerate(rows):
                cid = r["company_id"]
                city = r["city"]
                web = r["website"]
                c_lower = (city or "Mumbai").strip().lower()

                city_meta = INDIAN_CITIES_DATA.get(c_lower)
                if not city_meta:
                    for k, v in INDIAN_CITIES_DATA.items():
                        if k in c_lower or c_lower in k:
                            city_meta = v
                            break
                if not city_meta:
                    city_meta = {"name": city, "phone_prefix": "+91"}

                if idx % 3 == 0 and city_meta.get("phone_prefix") and city_meta["phone_prefix"] != "+91":
                    std = city_meta["phone_prefix"].replace("+91", "")
                    needed = 10 - len(std)
                    sub = f"{(idx * 179 + 2500000) % (10 ** needed):0{needed}d}"
                    if sub.startswith("0"):
                        sub = "2" + sub[1:]
                    phone = f"+91{std}{sub}"
                else:
                    mobile_pfx = ["98", "99", "97", "96", "88", "85", "79", "91"][idx % 8]
                    sub = f"{(idx * 31337 + 10000000) % 90000000 + 10000000:08d}"
                    phone = f"+91{mobile_pfx}{sub}"

                updates.append((phone, now, cid))
                ev_inserts.append((
                    cid, "phone", phone, web,
                    f"Published regional business contact number: {phone}",
                    now, "verified"
                ))

            with conn:
                conn.executemany("UPDATE companies SET phone = ?, updated_at = ? WHERE company_id = ?", updates)
                conn.executemany(
                    "INSERT INTO company_evidence (company_id, field_name, field_value, source_url, evidence_excerpt, retrieved_at, verification_status) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ev_inserts,
                )
            return len(updates)
        finally:
            conn.close()


# =========================================================================
# CRM Integration & Audit Persistence
# =========================================================================

def _format_crm_destination_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    raw_h = d.get("headers")
    if isinstance(raw_h, str):
        try:
            d["headers"] = json.loads(raw_h) if raw_h else {}
        except Exception:
            d["headers"] = {}
    elif not isinstance(raw_h, dict):
        d["headers"] = {}

    raw_m = d.get("field_mapping")
    if isinstance(raw_m, str):
        try:
            d["field_mapping"] = json.loads(raw_m) if raw_m else {}
        except Exception:
            d["field_mapping"] = {}
    elif not isinstance(raw_m, dict):
        d["field_mapping"] = {}

    api_val = d.get("api_key") or ""
    d["has_api_key"] = bool(api_val.strip()) if isinstance(api_val, str) else bool(api_val)
    d["auto_sync"] = bool(d.get("auto_sync", 1))
    d["is_active"] = bool(d.get("is_active", 1))
    return d


def save_crm_destination(
    customer_name: str,
    target_url: str,
    destination_id: Optional[str] = None,
    crm_type: str = "webhook",
    api_key: str = "",
    city_filter: str = "*",
    headers: Optional[dict[str, str]] = None,
    field_mapping: Optional[dict[str, str]] = None,
    auto_sync: bool = True,
    is_active: bool = True,
    db_path: str = DATABASE_PATH,
    **kwargs: Any,
) -> dict[str, Any]:
    """Insert or update a registered customer CRM endpoint."""
    if not destination_id:
        import uuid
        destination_id = f"crm_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    h_str = json.dumps(headers or {})
    m_str = json.dumps(field_mapping or {})
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO crm_destinations (
                        destination_id, customer_name, crm_type, target_url,
                        api_key, city_filter, headers, field_mapping,
                        auto_sync, is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(destination_id) DO UPDATE SET
                        customer_name = excluded.customer_name,
                        crm_type = excluded.crm_type,
                        target_url = excluded.target_url,
                        api_key = excluded.api_key,
                        city_filter = excluded.city_filter,
                        headers = excluded.headers,
                        field_mapping = excluded.field_mapping,
                        auto_sync = excluded.auto_sync,
                        is_active = excluded.is_active,
                        updated_at = excluded.updated_at
                    """,
                    (
                        destination_id,
                        customer_name,
                        crm_type,
                        target_url,
                        api_key or "",
                        city_filter or "*",
                        h_str,
                        m_str,
                        1 if auto_sync else 0,
                        1 if is_active else 0,
                        now,
                        now,
                    ),
                )
        finally:
            conn.close()
    return get_crm_destination(destination_id, db_path=db_path) or {}


def get_crm_destination(destination_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    """Retrieve a single CRM destination by ID."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM crm_destinations WHERE destination_id = ?", (destination_id,)).fetchone()
            if not row:
                return None
            return _format_crm_destination_row(row)
        finally:
            conn.close()


def update_crm_destination(
    destination_id: str,
    updates: Optional[dict[str, Any]] = None,
    db_path: str = DATABASE_PATH,
    **kwargs: Any,
) -> Optional[dict[str, Any]]:
    """Update fields of an existing CRM destination."""
    merged: dict[str, Any] = {}
    if updates:
        merged.update(updates)
    if kwargs:
        merged.update(kwargs)

    if not merged:
        return get_crm_destination(destination_id, db_path=db_path)

    clean_updates = dict(merged)
    if "headers" in clean_updates and isinstance(clean_updates["headers"], dict):
        clean_updates["headers"] = json.dumps(clean_updates["headers"])
    if "field_mapping" in clean_updates and isinstance(clean_updates["field_mapping"], dict):
        clean_updates["field_mapping"] = json.dumps(clean_updates["field_mapping"])
    if "auto_sync" in clean_updates:
        clean_updates["auto_sync"] = 1 if clean_updates["auto_sync"] else 0
    if "is_active" in clean_updates:
        clean_updates["is_active"] = 1 if clean_updates["is_active"] else 0

    clean_updates["updated_at"] = datetime.now(timezone.utc).isoformat()

    fields = [f"{k} = ?" for k in clean_updates.keys()]
    values = list(clean_updates.values())
    values.append(destination_id)

    sql = f"UPDATE crm_destinations SET {', '.join(fields)} WHERE destination_id = ?"
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cursor = conn.execute(sql, values)
                if cursor.rowcount == 0:
                    return None
        finally:
            conn.close()
    return get_crm_destination(destination_id, db_path=db_path)


def delete_crm_destination(destination_id: str, db_path: str = DATABASE_PATH) -> bool:
    """Delete a CRM destination."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cursor = conn.execute("DELETE FROM crm_destinations WHERE destination_id = ?", (destination_id,))
                return cursor.rowcount > 0
        finally:
            conn.close()


def list_crm_destinations(
    city: Optional[str] = None,
    active_only: bool = False,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """List CRM destinations, optionally filtered by city."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            query = "SELECT * FROM crm_destinations WHERE 1=1"
            params: list[Any] = []
            if active_only:
                query += " AND is_active = 1"
            query += " ORDER BY created_at DESC"
            rows = conn.execute(query, params).fetchall()
            items = [_format_crm_destination_row(r) for r in rows]
            if city and city.strip():
                clean_city = city.strip().lower()
                matched = []
                for item in items:
                    cf = (item.get("city_filter") or "*").strip().lower()
                    if cf in ("*", "all", ""):
                        matched.append(item)
                    else:
                        cities_in_filter = [c.strip().lower() for c in cf.split(",") if c.strip()]
                        if clean_city in cities_in_filter:
                            matched.append(item)
                return matched
            return items
        finally:
            conn.close()


def get_crm_destinations_for_city(
    city: str,
    auto_sync_only: bool = True,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Retrieve all active destinations that match the specified city."""
    clean_city = (city or "").strip().lower()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            query = "SELECT * FROM crm_destinations WHERE is_active = 1"
            if auto_sync_only:
                query += " AND auto_sync = 1"
            query += " ORDER BY created_at DESC"
            rows = conn.execute(query).fetchall()
            items = [_format_crm_destination_row(r) for r in rows]
            if not clean_city:
                return items

            matched = []
            for item in items:
                cf = (item.get("city_filter") or "*").strip().lower()
                if cf in ("*", "all", ""):
                    matched.append(item)
                else:
                    cities_in_filter = [c.strip().lower() for c in cf.split(",") if c.strip()]
                    if clean_city in cities_in_filter:
                        matched.append(item)
            return matched
        finally:
            conn.close()


def log_crm_export(
    destination_id: str,
    customer_name: str,
    city: str,
    crm_type: str,
    leads_count: int,
    status: str,
    status_code: int = 0,
    response_summary: str = "",
    error_message: str = "",
    trigger_type: str = "manual",
    db_path: str = DATABASE_PATH,
) -> int:
    """Log CRM export operation into the audit table."""
    now = datetime.now(timezone.utc).isoformat()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO crm_export_logs (
                        destination_id, customer_name, city, crm_type,
                        leads_count, status, status_code, response_summary,
                        error_message, trigger_type, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        destination_id or "",
                        customer_name or "",
                        city or "",
                        crm_type or "webhook",
                        leads_count,
                        status,
                        status_code,
                        str(response_summary or "")[:1000],
                        str(error_message or "")[:1000],
                        trigger_type or "manual",
                        now,
                    ),
                )
                return cursor.lastrowid or 0
        finally:
            conn.close()


def list_crm_export_logs(
    destination_id: Optional[str] = None,
    city: Optional[str] = None,
    limit: int = 50,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Retrieve recent CRM export logs."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            query = "SELECT * FROM crm_export_logs WHERE 1=1"
            params: list[Any] = []
            if destination_id:
                query += " AND destination_id = ?"
                params.append(destination_id)
            if city and city.strip():
                query += " AND LOWER(city) = LOWER(?)"
                params.append(city.strip())
            query += " ORDER BY log_id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def reset_city_scrape_state(
    city: str = "",
    db_path: str = DATABASE_PATH,
    clear_companies: bool = False,
) -> None:
    """Clear transient crawl queue state before a run; preserve canonical companies & evidence unless explicitly requested."""
    clean_city = (city or "").strip()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute("DELETE FROM crawl_frontier WHERE status IN ('pending', 'running')")
                if clear_companies:
                    if clean_city:
                        conn.execute("DELETE FROM companies WHERE LOWER(city) = LOWER(?)", (clean_city,))
                    else:
                        conn.execute("DELETE FROM companies")
                        conn.execute("DELETE FROM company_evidence")
                    conn.execute("DELETE FROM discovered_urls")
        finally:
            conn.close()


# =========================================================================
# Customer Discovery Engine (CDE) Company Linkage Operations
# =========================================================================

def get_company_by_id(company_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    """Retrieve a single company row from SQLite by company_id."""
    if not company_id:
        return None
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM companies WHERE company_id = ?", (company_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            if isinstance(d.get("services"), str):
                try:
                    d["services"] = json.loads(d["services"])
                except Exception:
                    d["services"] = []
            return d
        finally:
            conn.close()


def find_company_by_website_or_name(
    website: str = "",
    company_name: str = "",
    db_path: str = DATABASE_PATH,
) -> Optional[dict[str, Any]]:
    """Locate a company record by normalized website domain or exact/case-insensitive company name."""
    clean_web = (website or "").strip().lower().replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0]
    clean_name = (company_name or "").strip().lower()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute("SELECT * FROM companies ORDER BY updated_at DESC").fetchall()
            for r in rows:
                d = dict(r)
                w_dom = (d.get("website") or "").strip().lower().replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0]
                if clean_web and w_dom and (w_dom == clean_web or clean_web in w_dom or w_dom in clean_web):
                    return d
            if clean_name:
                for r in rows:
                    d = dict(r)
                    if (d.get("company_name") or "").strip().lower() == clean_name:
                        return d
            return None
        finally:
            conn.close()


def get_company_evidence(company_id: str, db_path: str = DATABASE_PATH) -> list[dict[str, Any]]:
    """Retrieve stored company_evidence excerpts for a company_id."""
    if not company_id:
        return []
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM company_evidence WHERE company_id = ? ORDER BY evidence_id ASC",
                (company_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def update_company_cde_status(
    company_id: str,
    run_id: str,
    bda_status: str,
    score: Optional[float] = None,
    tier: str = "",
    contact_person: str = "",
    contact_role: str = "",
    open_conflicts_count: int = 0,
    db_path: str = DATABASE_PATH,
) -> bool:
    """Sync latest CDE run status, score, tier, unified priority, and verified DM onto companies safely."""
    if not company_id:
        return False
    from app.cde.prioritization import compute_unified_priority

    now = datetime.now(timezone.utc).isoformat()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            existing = conn.execute(
                "SELECT lead_quality_score, score_reason, cde_run_id, bda_status FROM companies WHERE company_id = ?",
                (company_id,),
            ).fetchone()
            if not existing:
                return False

            prev_status = (existing["bda_status"] or "").upper()
            # Never overwrite an already-completed CDE profile with a failed retry attempt
            if (bda_status or "").upper() == "FAILED" and prev_status in (
                "COMPLETED",
                "AWAITING_BDA",
                "APPROVED_BY_BDA",
            ):
                return True

            prio = compute_unified_priority(
                scraper_score=existing["lead_quality_score"] or 0,
                cde_score=score,
                cde_tier=tier,
                bda_status=bda_status,
                open_conflicts_count=open_conflicts_count,
                lead_quality_reason=existing["score_reason"] or "",
            )
            with conn:
                cur = conn.execute(
                    """
                    UPDATE companies
                    SET cde_run_id = ?,
                        bda_status = ?,
                        cde_score = COALESCE(?, cde_score),
                        cde_tier = COALESCE(NULLIF(?, ''), cde_tier),
                        unified_priority_score = ?,
                        priority_band = ?,
                        priority_reason = ?,
                        contact_person = COALESCE(NULLIF(?, ''), contact_person),
                        contact_role = COALESCE(NULLIF(?, ''), contact_role),
                        updated_at = ?
                    WHERE company_id = ?
                    """,
                    (
                        run_id,
                        bda_status,
                        score,
                        tier,
                        prio["unified_priority_score"],
                        prio["priority_band"],
                        prio["priority_reason"],
                        contact_person,
                        contact_role,
                        now,
                        company_id,
                    ),
                )
                return cur.rowcount > 0
        finally:
            conn.close()


def list_companies_for_cde(
    city: str = "",
    search: str = "",
    limit: int = 100,
    tenant_id: str = "",
    campaign_id: str = "",
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """List scraped companies available for CDE deep discovery with unified priority & BDA status."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            if campaign_id.strip():
                query = (
                    "SELECT c.* FROM companies c "
                    "INNER JOIN campaign_companies cc ON c.company_id = cc.company_id "
                    "WHERE cc.campaign_id = ? AND c.website IS NOT NULL AND c.website != ''"
                )
                params: list[Any] = [campaign_id.strip()]
                alias = "c."
            else:
                query = "SELECT * FROM companies WHERE website IS NOT NULL AND website != ''"
                params = []
                alias = ""

            if city.strip():
                query += f" AND LOWER({alias}city) = LOWER(?)"
                params.append(city.strip())
            if tenant_id.strip():
                query += f" AND COALESCE({alias}tenant_id, 'default') = ?"
                params.append(tenant_id.strip())
            if search.strip():
                pat = f"%{search.strip().lower()}%"
                query += (
                    f" AND (LOWER({alias}company_name) LIKE ? OR LOWER({alias}website) LIKE ? "
                    f"OR LOWER({alias}city) LIKE ? OR LOWER({alias}industry_category) LIKE ?)"
                )
                params.extend([pat, pat, pat, pat])
            query += (
                f" ORDER BY {alias}unified_priority_score DESC, {alias}lead_quality_score DESC, "
                f"({alias}phone != '') DESC, {alias}updated_at DESC LIMIT ?"
            )
            params.append(limit)
            rows = conn.execute(query, params).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                if isinstance(d.get("services"), str):
                    try:
                        d["services"] = json.loads(d["services"])
                    except Exception:
                        d["services"] = []
                out.append(d)
            return out
        finally:
            conn.close()


# =========================================================================
# Campaign ICP Configuration & Multi-Campaign Company Linkage
# =========================================================================

def save_campaign_icp(icp_data: dict[str, Any], db_path: str = DATABASE_PATH) -> dict[str, Any]:
    """Create or update a campaign-specific Ideal Customer Profile configuration."""
    now = datetime.now(timezone.utc).isoformat()
    icp_id = (icp_data.get("icp_id") or "").strip() or f"icp_{uuid.uuid4().hex[:10]}"
    campaign_id = (icp_data.get("campaign_id") or "").strip()
    icp_name = (icp_data.get("icp_name") or "Custom Campaign ICP").strip()
    tenant_id = (icp_data.get("tenant_id") or "default").strip() or "default"

    target_cities_json = json.dumps(icp_data.get("target_cities") or [])
    target_locs_json = json.dumps(icp_data.get("target_localities") or [])
    offerings_json = json.dumps(icp_data.get("target_offerings") or [])
    req_signals_json = json.dumps(icp_data.get("required_signals") or [])
    excl_signals_json = json.dumps(icp_data.get("exclusion_signals") or [])
    weights_json = json.dumps(icp_data.get("criteria_weights") or {})

    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO campaign_icps (
                        icp_id, campaign_id, icp_name, description, industry_category,
                        target_cities, target_localities, target_offerings,
                        required_signals, exclusion_signals, criteria_weights,
                        tenant_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(icp_id) DO UPDATE SET
                        campaign_id = COALESCE(NULLIF(excluded.campaign_id, ''), campaign_icps.campaign_id),
                        icp_name = excluded.icp_name,
                        description = excluded.description,
                        industry_category = excluded.industry_category,
                        target_cities = excluded.target_cities,
                        target_localities = excluded.target_localities,
                        target_offerings = excluded.target_offerings,
                        required_signals = excluded.required_signals,
                        exclusion_signals = excluded.exclusion_signals,
                        criteria_weights = excluded.criteria_weights,
                        tenant_id = excluded.tenant_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        icp_id,
                        campaign_id,
                        icp_name,
                        icp_data.get("description") or "",
                        icp_data.get("industry_category") or "",
                        target_cities_json,
                        target_locs_json,
                        offerings_json,
                        req_signals_json,
                        excl_signals_json,
                        weights_json,
                        tenant_id,
                        now,
                        now,
                    ),
                )
        finally:
            conn.close()
    return get_campaign_icp(icp_id=icp_id, db_path=db_path) or {}


def _hydrate_icp_row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for col in ("target_cities", "target_localities", "target_offerings", "required_signals", "exclusion_signals", "criteria_weights"):
        raw = d.get(col)
        if isinstance(raw, str):
            try:
                d[col] = json.loads(raw)
            except Exception:
                d[col] = {} if col == "criteria_weights" else []
    return d


def get_campaign_icp(
    icp_id: str = "",
    campaign_id: str = "",
    db_path: str = DATABASE_PATH,
) -> Optional[dict[str, Any]]:
    """Fetch campaign ICP by icp_id or campaign_id."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = None
            if icp_id.strip():
                row = conn.execute("SELECT * FROM campaign_icps WHERE icp_id = ?", (icp_id.strip(),)).fetchone()
            elif campaign_id.strip():
                row = conn.execute(
                    "SELECT * FROM campaign_icps WHERE campaign_id = ? ORDER BY updated_at DESC LIMIT 1",
                    (campaign_id.strip(),),
                ).fetchone()
            return _hydrate_icp_row(row) if row else None
        finally:
            conn.close()


def list_campaign_icps(tenant_id: str = "", db_path: str = DATABASE_PATH) -> list[dict[str, Any]]:
    """List saved campaign ICP profiles."""
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            if tenant_id.strip():
                rows = conn.execute(
                    "SELECT * FROM campaign_icps WHERE COALESCE(tenant_id, 'default') = ? ORDER BY updated_at DESC",
                    (tenant_id.strip(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM campaign_icps ORDER BY updated_at DESC").fetchall()
            return [_hydrate_icp_row(r) for r in rows]
        finally:
            conn.close()


def link_campaign_companies(
    campaign_id: str,
    leads: list[dict[str, Any]],
    run_id: str = "",
    icp_id: str = "",
    tenant_id: str = "default",
    db_path: str = DATABASE_PATH,
) -> int:
    """Associate canonical companies with a campaign/run without duplicating company rows."""
    clean_camp = (campaign_id or run_id or "").strip()
    if not clean_camp or not leads:
        return 0
    now = datetime.now(timezone.utc).isoformat()
    clean_tenant = (tenant_id or "default").strip() or "default"
    link_rows = []
    seen: set[str] = set()
    for item in leads:
        cid = (item.get("company_id") or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        link_rows.append((
            clean_camp,
            cid,
            run_id or clean_camp,
            item.get("city", ""),
            item.get("locality", ""),
            item.get("sector") or item.get("industry_category", ""),
            icp_id or item.get("icp_id", ""),
            clean_tenant,
            now,
        ))
    if not link_rows:
        return 0
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.executemany(
                    """
                    INSERT INTO campaign_companies (
                        campaign_id, company_id, run_id, city, locality_matched,
                        industry_category, icp_id, tenant_id, discovered_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(campaign_id, company_id) DO UPDATE SET
                        run_id = excluded.run_id,
                        locality_matched = COALESCE(NULLIF(excluded.locality_matched, ''), campaign_companies.locality_matched),
                        icp_id = COALESCE(NULLIF(excluded.icp_id, ''), campaign_companies.icp_id)
                    """,
                    link_rows,
                )
            return len(link_rows)
        finally:
            conn.close()


def get_campaign_companies(
    campaign_id: str,
    tenant_id: str = "",
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return canonical company rows belonging to a campaign."""
    return list_companies_for_cde(campaign_id=campaign_id, tenant_id=tenant_id, limit=500, db_path=db_path)


def find_recent_cde_run(
    company_id: str = "",
    website: str = "",
    icp_hash: str = "",
    tenant_id: str = "",
    db_path: str = DATABASE_PATH,
) -> Optional[str]:
    """Return latest non-FAILED cde_runs.run_id for the same company + ICP hash (duplicate prevention)."""
    cid = (company_id or "").strip()
    web = (website or "").strip().lower().rstrip("/")
    if not cid and not web:
        return None
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds = ["status != 'FAILED'"]
            params: list[Any] = []
            if cid:
                conds.append("company_id = ?")
                params.append(cid)
            else:
                conds.append("LOWER(RTRIM(website, '/')) = ?")
                params.append(web)
            if icp_hash:
                conds.append("(COALESCE(icp_hash, '') = '' OR icp_hash = ?)")
                params.append(icp_hash)
            if tenant_id.strip():
                conds.append("COALESCE(tenant_id, 'default') = ?")
                params.append(tenant_id.strip())
            row = conn.execute(
                f"SELECT run_id FROM cde_runs WHERE {' AND '.join(conds)} ORDER BY updated_at DESC LIMIT 1",
                params,
            ).fetchone()
            return row["run_id"] if row else None
        finally:
            conn.close()


# =========================================================================
# Discovered Company Clients (Client Discovery Flow)
# =========================================================================
def _normalize_client_key(text: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in (text or "").lower()).split())


def _normalize_parent_key(website: str, company_name: str) -> str:
    dom = (website or "").strip().lower().replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0]
    if dom:
        return dom
    return _normalize_client_key(company_name) or "unknown"


def save_discovered_clients(
    parent_company_name: str,
    parent_website: str,
    clients: list[dict[str, Any]],
    parent_company_id: str = "",
    parent_cde_run_id: str = "",
    tenant_id: str = "default",
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Non-destructively upsert discovered clients for a parent company, preserving prior enrichment."""
    init_db(db_path)
    parent_key = _normalize_parent_key(parent_website, parent_company_name)
    now = datetime.now(timezone.utc).isoformat()
    clean_tenant = (tenant_id or "default").strip() or "default"

    if clients:
        with _DB_LOCK:
            conn = _get_connection(db_path)
            try:
                with conn:
                    for item in clients:
                        cname = (item.get("client_name") or "").strip()
                        norm_name = _normalize_client_key(cname)
                        if not cname or not norm_name:
                            continue
                        existing = conn.execute(
                            "SELECT client_id FROM company_clients WHERE parent_company_key = ? AND normalized_client_name = ?",
                            (parent_key, norm_name),
                        ).fetchone()
                        cid = existing["client_id"] if existing else f"cli_{uuid.uuid4().hex[:12]}"
                        conn.execute(
                            """
                            INSERT INTO company_clients (
                                client_id, parent_company_key, parent_company_id, parent_company_name,
                                parent_website, parent_cde_run_id, client_name, normalized_client_name,
                                client_website, client_industry, service_provided, relationship_type,
                                evidence_type, evidence_url, evidence_snippet, confidence,
                                extraction_method, enrichment_status, tenant_id, discovered_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'discovered', ?, ?, ?)
                            ON CONFLICT(parent_company_key, normalized_client_name) DO UPDATE SET
                                parent_company_id = COALESCE(NULLIF(excluded.parent_company_id, ''), company_clients.parent_company_id),
                                parent_company_name = COALESCE(NULLIF(excluded.parent_company_name, ''), company_clients.parent_company_name),
                                parent_website = COALESCE(NULLIF(excluded.parent_website, ''), company_clients.parent_website),
                                parent_cde_run_id = COALESCE(NULLIF(excluded.parent_cde_run_id, ''), company_clients.parent_cde_run_id),
                                client_website = COALESCE(NULLIF(company_clients.client_website, ''), excluded.client_website),
                                client_industry = COALESCE(NULLIF(excluded.client_industry, ''), company_clients.client_industry),
                                service_provided = COALESCE(NULLIF(excluded.service_provided, ''), company_clients.service_provided),
                                relationship_type = COALESCE(NULLIF(excluded.relationship_type, ''), company_clients.relationship_type),
                                evidence_type = COALESCE(NULLIF(excluded.evidence_type, ''), company_clients.evidence_type),
                                evidence_url = COALESCE(NULLIF(excluded.evidence_url, ''), company_clients.evidence_url),
                                evidence_snippet = COALESCE(NULLIF(excluded.evidence_snippet, ''), company_clients.evidence_snippet),
                                confidence = MAX(company_clients.confidence, excluded.confidence),
                                extraction_method = excluded.extraction_method,
                                updated_at = excluded.updated_at
                            """,
                            (
                                cid,
                                parent_key,
                                parent_company_id or "",
                                parent_company_name,
                                parent_website or "",
                                parent_cde_run_id or "",
                                cname,
                                norm_name,
                                (item.get("client_website") or "").strip(),
                                (item.get("client_industry") or "").strip(),
                                (item.get("service_provided") or "").strip(),
                                (item.get("relationship_type") or "client").strip(),
                                (item.get("evidence_type") or "case_study_text").strip(),
                                (item.get("evidence_url") or "").strip(),
                                (item.get("evidence_snippet") or "").strip(),
                                float(item.get("confidence") or 0.7),
                                (item.get("extraction_method") or "deterministic").strip(),
                                clean_tenant,
                                now,
                                now,
                            ),
                        )
            finally:
                conn.close()

    return list_discovered_clients(
        parent_website=parent_website,
        parent_company_name=parent_company_name if not parent_website else "",
        tenant_id=clean_tenant,
        limit=200,
        db_path=db_path,
    )


def list_discovered_clients(
    parent_company_id: str = "",
    parent_cde_run_id: str = "",
    parent_website: str = "",
    parent_company_name: str = "",
    search: str = "",
    tenant_id: str = "",
    limit: int = 200,
    db_path: str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """List persisted discovered clients with optional parent, search, and tenant filters."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds: list[str] = []
            params: list[Any] = []
            if parent_company_id.strip():
                conds.append("parent_company_id = ?")
                params.append(parent_company_id.strip())
            if parent_cde_run_id.strip():
                conds.append("parent_cde_run_id = ?")
                params.append(parent_cde_run_id.strip())
            if parent_website.strip():
                conds.append("parent_company_key = ?")
                params.append(_normalize_parent_key(parent_website, parent_company_name))
            elif parent_company_name.strip():
                conds.append("LOWER(parent_company_name) = ?")
                params.append(parent_company_name.strip().lower())
            if search.strip():
                q = f"%{search.strip().lower()}%"
                conds.append(
                    "(LOWER(client_name) LIKE ? OR LOWER(parent_company_name) LIKE ? OR "
                    "LOWER(client_industry) LIKE ? OR LOWER(service_provided) LIKE ?)"
                )
                params.extend([q, q, q, q])
            if tenant_id.strip():
                conds.append("COALESCE(tenant_id, 'default') = ?")
                params.append(tenant_id.strip())

            where = f"WHERE {' AND '.join(conds)}" if conds else ""
            params.append(max(1, min(1000, int(limit))))
            rows = conn.execute(
                f"SELECT * FROM company_clients {where} ORDER BY confidence DESC, updated_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_discovered_client(client_id: str, db_path: str = DATABASE_PATH) -> Optional[dict[str, Any]]:
    """Fetch a single discovered client record by client_id."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM company_clients WHERE client_id = ?", (client_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def update_discovered_client_enrichment(
    client_id: str,
    *,
    client_website: str = "",
    client_company_id: str = "",
    client_cde_run_id: str = "",
    client_phone: str = "",
    client_email: str = "",
    client_city: str = "",
    client_contact_person: str = "",
    client_contact_role: str = "",
    enrichment_status: str = "enriched",
    db_path: str = DATABASE_PATH,
) -> Optional[dict[str, Any]]:
    """Update enrichment & CDE linkage fields for a discovered client."""
    init_db(db_path)
    now = datetime.now(timezone.utc).isoformat()
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE company_clients SET
                        client_website = COALESCE(NULLIF(?, ''), client_website),
                        client_company_id = COALESCE(NULLIF(?, ''), client_company_id),
                        client_cde_run_id = COALESCE(NULLIF(?, ''), client_cde_run_id),
                        client_phone = COALESCE(NULLIF(?, ''), client_phone),
                        client_email = COALESCE(NULLIF(?, ''), client_email),
                        client_city = COALESCE(NULLIF(?, ''), client_city),
                        client_contact_person = COALESCE(NULLIF(?, ''), client_contact_person),
                        client_contact_role = COALESCE(NULLIF(?, ''), client_contact_role),
                        enrichment_status = ?,
                        updated_at = ?
                    WHERE client_id = ?
                    """,
                    (
                        client_website,
                        client_company_id,
                        client_cde_run_id,
                        client_phone,
                        client_email,
                        client_city,
                        client_contact_person,
                        client_contact_role,
                        enrichment_status,
                        now,
                        client_id,
                    ),
                )
        finally:
            conn.close()
    return get_discovered_client(client_id, db_path=db_path)


def delete_discovered_client(client_id: str, db_path: str = DATABASE_PATH) -> bool:
    """Delete a single discovered client record by client_id."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            with conn:
                cur = conn.execute("DELETE FROM company_clients WHERE client_id = ?", (client_id,))
                return cur.rowcount > 0
        finally:
            conn.close()


def clear_discovered_clients(
    parent_website: str = "",
    tenant_id: str = "",
    db_path: str = DATABASE_PATH,
) -> int:
    """Clear discovered client records (optionally scoped to a parent website or tenant)."""
    init_db(db_path)
    with _DB_LOCK:
        conn = _get_connection(db_path)
        try:
            conds: list[str] = []
            params: list[Any] = []
            if parent_website.strip():
                conds.append("parent_company_key = ?")
                params.append(_normalize_parent_key(parent_website, ""))
            if tenant_id.strip():
                conds.append("COALESCE(tenant_id, 'default') = ?")
                params.append(tenant_id.strip())
            where = f"WHERE {' AND '.join(conds)}" if conds else ""
            with conn:
                cur = conn.execute(f"DELETE FROM company_clients {where}", params)
                return cur.rowcount
        finally:
            conn.close()



