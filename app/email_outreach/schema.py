"""SQLite database schema and idempotent migrations for Email Outreach."""
from __future__ import annotations

import sqlite3


def init_email_tables(conn: sqlite3.Connection) -> None:
    """Create email outreach tables and indexes on an active SQLite connection."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_sender_profiles (
            profile_id TEXT PRIMARY KEY,
            profile_name TEXT NOT NULL,
            sender_name TEXT NOT NULL,
            sender_email TEXT NOT NULL,
            company_name TEXT NOT NULL,
            company_website TEXT DEFAULT '',
            designation TEXT DEFAULT '',
            company_description TEXT DEFAULT '',
            products_services TEXT DEFAULT '',
            usp TEXT DEFAULT '',
            target_customer_profile TEXT DEFAULT '',
            value_proposition TEXT DEFAULT '',
            preferred_tone TEXT DEFAULT 'professional',
            default_signature TEXT DEFAULT '',
            is_default INTEGER DEFAULT 0,
            tenant_id TEXT DEFAULT 'default',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_sender_tenant ON email_sender_profiles(tenant_id);")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_campaigns (
            campaign_id TEXT PRIMARY KEY,
            campaign_name TEXT NOT NULL,
            objective TEXT DEFAULT '',
            source_scrape_campaign_id TEXT DEFAULT '',
            sender_profile_id TEXT DEFAULT '',
            sender_profile_json TEXT DEFAULT '{}',
            target_industry TEXT DEFAULT '',
            target_city TEXT DEFAULT '',
            selected_company_ids_json TEXT DEFAULT '[]',
            qualification_filters_json TEXT DEFAULT '{}',
            promoted_offering TEXT DEFAULT '',
            value_proposition TEXT DEFAULT '',
            email_tone TEXT DEFAULT 'professional',
            call_to_action TEXT DEFAULT '',
            max_recipients INTEGER DEFAULT 50,
            daily_sending_limit INTEGER DEFAULT 25,
            generation_settings_json TEXT DEFAULT '{}',
            approval_mode TEXT DEFAULT 'manual',
            auto_send_enabled INTEGER DEFAULT 0,
            status TEXT DEFAULT 'draft',
            total_selected_leads INTEGER DEFAULT 0,
            total_eligible_leads INTEGER DEFAULT 0,
            total_generated_emails INTEGER DEFAULT 0,
            total_approved_emails INTEGER DEFAULT 0,
            total_queued_emails INTEGER DEFAULT 0,
            total_sent_emails INTEGER DEFAULT 0,
            total_failed_emails INTEGER DEFAULT 0,
            total_suppressed_emails INTEGER DEFAULT 0,
            tenant_id TEXT DEFAULT 'default',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT DEFAULT ''
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_campaigns_status ON email_campaigns(status);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_campaigns_scrape ON email_campaigns(source_scrape_campaign_id);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_campaigns_tenant ON email_campaigns(tenant_id);")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_messages (
            email_id TEXT PRIMARY KEY,
            campaign_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            recipient_email TEXT NOT NULL,
            recipient_name TEXT DEFAULT '',
            recipient_role TEXT DEFAULT '',
            recipient_company TEXT DEFAULT '',
            subject TEXT NOT NULL,
            body_text TEXT NOT NULL,
            body_html TEXT DEFAULT '',
            personalization_context_json TEXT DEFAULT '{}',
            evidence_references_json TEXT DEFAULT '[]',
            cde_run_id TEXT DEFAULT '',
            email_status TEXT DEFAULT 'draft',
            approval_status TEXT DEFAULT 'pending',
            provider_name TEXT DEFAULT 'smtp',
            provider_message_id TEXT DEFAULT '',
            provider_response TEXT DEFAULT '',
            idempotency_key TEXT UNIQUE NOT NULL,
            unsubscribe_token TEXT UNIQUE NOT NULL,
            dispatch_phase TEXT DEFAULT '',
            retry_count INTEGER DEFAULT 0,
            max_retries INTEGER DEFAULT 3,
            next_attempt_at REAL DEFAULT 0,
            locked_at TEXT DEFAULT '',
            last_error TEXT DEFAULT '',
            is_followup INTEGER DEFAULT 0,
            parent_email_id TEXT DEFAULT '',
            followup_step INTEGER DEFAULT 0,
            sent_at TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(campaign_id) REFERENCES email_campaigns(campaign_id) ON DELETE CASCADE,
            FOREIGN KEY(company_id) REFERENCES companies(company_id) ON DELETE CASCADE,
            UNIQUE(campaign_id, company_id, recipient_email, followup_step)
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_msgs_campaign ON email_messages(campaign_id, email_status);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_msgs_company ON email_messages(company_id);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_msgs_recipient ON email_messages(LOWER(recipient_email));")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_msgs_queue ON email_messages(email_status, next_attempt_at);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_msgs_sent_at ON email_messages(sent_at);")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_suppressions (
            suppression_id INTEGER PRIMARY KEY AUTOINCREMENT,
            email_address TEXT UNIQUE NOT NULL,
            reason TEXT NOT NULL,
            source TEXT DEFAULT 'system',
            company_id TEXT DEFAULT '',
            campaign_id TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            suppressed_at TEXT NOT NULL
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_suppressions_addr ON email_suppressions(LOWER(email_address));")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id TEXT DEFAULT '',
            email_id TEXT DEFAULT '',
            company_id TEXT DEFAULT '',
            recipient_email TEXT DEFAULT '',
            event_type TEXT NOT NULL,
            details_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_events_campaign ON email_events(campaign_id, event_id DESC);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_events_email ON email_events(email_id, event_id DESC);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_events_created ON email_events(created_at DESC);")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_followups (
            followup_id TEXT PRIMARY KEY,
            campaign_id TEXT NOT NULL,
            parent_email_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            recipient_email TEXT NOT NULL,
            step_number INTEGER DEFAULT 1,
            delay_days INTEGER DEFAULT 3,
            scheduled_for TEXT NOT NULL,
            template_name TEXT DEFAULT 'gentle_checkin',
            status TEXT DEFAULT 'scheduled',
            reply_detected INTEGER DEFAULT 0,
            reply_detection_source TEXT DEFAULT '',
            cancellation_reason TEXT DEFAULT '',
            generated_email_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(campaign_id) REFERENCES email_campaigns(campaign_id) ON DELETE CASCADE,
            FOREIGN KEY(parent_email_id) REFERENCES email_messages(email_id) ON DELETE CASCADE
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_followups_campaign ON email_followups(campaign_id, status);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_followups_recipient ON email_followups(LOWER(recipient_email));")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_automation_rules (
            rule_id TEXT PRIMARY KEY,
            rule_name TEXT NOT NULL,
            enabled INTEGER DEFAULT 1,
            target_city TEXT DEFAULT '*',
            target_industry TEXT DEFAULT '*',
            sender_profile_id TEXT NOT NULL,
            promoted_offering TEXT DEFAULT '',
            value_proposition TEXT DEFAULT '',
            email_tone TEXT DEFAULT 'professional',
            call_to_action TEXT DEFAULT '',
            qualification_filters_json TEXT DEFAULT '{}',
            max_recipients INTEGER DEFAULT 25,
            daily_sending_limit INTEGER DEFAULT 25,
            approval_mode TEXT DEFAULT 'manual',
            auto_send_enabled INTEGER DEFAULT 0,
            tenant_id TEXT DEFAULT 'default',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_automation_executions (
            execution_id INTEGER PRIMARY KEY AUTOINCREMENT,
            scrape_campaign_id TEXT NOT NULL,
            rule_id TEXT NOT NULL,
            email_campaign_id TEXT DEFAULT '',
            status TEXT DEFAULT 'completed',
            created_at TEXT NOT NULL,
            UNIQUE(scrape_campaign_id, rule_id)
        );
    """)
