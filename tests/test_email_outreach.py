"""Comprehensive unit and integration tests for AI-Powered Personalized Email Outreach.

All tests run against isolated temporary SQLite databases and either mocked SMTP
factories or a local loopback (127.0.0.1) in-process test SMTP socket server.
No real external emails are ever transmitted.
"""
from __future__ import annotations

import json
import os
import smtplib
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Optional
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.cde.llm import LLMProvider, LLMUnavailable
from app.email_outreach.api import build_email_router
from app.email_outreach.config import EmailOutreachSettings, get_email_settings
from app.email_outreach.email_campaign import (
    approve_or_reject_campaign_emails,
    approve_or_reject_message,
    cancel_email_campaign,
    create_outreach_campaign,
    edit_email_message_content,
    generate_emails_for_campaign,
    pause_email_campaign,
    process_scrape_campaign_completion,
    regenerate_single_email,
    resume_email_campaign,
)
from app.email_outreach.email_generator import generate_personalized_email
from app.email_outreach.email_provider import BaseEmailProvider, OutboundEmailPayload, ProviderSendResult, ProviderTestResult
from app.email_outreach.email_queue import (
    enqueue_approved_messages,
    process_one_queued_message,
    recover_stale_in_flight_messages,
)
from app.email_outreach.email_service import EmailOutreachService
from app.email_outreach.email_suppression import add_suppression, is_email_suppressed, process_unsubscribe_token
from app.email_outreach.email_tracking import export_campaign_results_csv, get_campaign_analytics, list_email_events
from app.email_outreach.email_validation import assess_company_eligibility, query_leads_for_outreach, validate_email_syntax
from app.email_outreach.followups import (
    list_followups,
    mark_reply_detected,
    prepare_followup_draft,
    schedule_followups_for_campaign,
)
from app.email_outreach.models import GeneratedEmailSections
from app.email_outreach.persistence import (
    get_email_campaign,
    get_email_message,
    list_campaign_messages,
    save_automation_rule,
    save_sender_profile,
)
from app.email_outreach.personalization import build_personalization_context, validate_sender_profile
from app.email_outreach.smtp_provider import SMTPProvider
from app.main import app as main_app
from app.services.persistence import _get_connection, init_db


class _LoopbackTestSMTPServer:
    """Minimal RFC 5321 local loopback SMTP server on 127.0.0.1 for wire-protocol tests (Python 3.12 safe)."""

    def __init__(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self.port: int = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self.received_messages: list[dict[str, Any]] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except Exception:
            pass
        self._thread.join(timeout=2.0)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(2.0)
            conn.sendall(b"220 localhost DakiniTestSMTP\r\n")
            buf = b""
            in_data = False
            data_buf = []
            mail_from = ""
            rcpt_to: list[str] = []

            def _read_line() -> Optional[bytes]:
                nonlocal buf
                while b"\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return None
                    buf += chunk
                line, buf = buf.split(b"\n", 1)
                return line.rstrip(b"\r")

            while not self._stop.is_set():
                try:
                    raw = _read_line()
                except Exception:
                    break
                if raw is None:
                    break
                if in_data:
                    if raw == b".":
                        in_data = False
                        self.received_messages.append({
                            "mail_from": mail_from,
                            "rcpt_to": list(rcpt_to),
                            "raw_data": b"\r\n".join(data_buf).decode("utf-8", errors="replace"),
                        })
                        data_buf.clear()
                        conn.sendall(b"250 2.0.0 OK queued as test-msg\r\n")
                    else:
                        data_buf.append(raw[1:] if raw.startswith(b"..") else raw)
                    continue

                line = raw.decode("utf-8", errors="replace")
                upper = line.upper()
                if upper.startswith("EHLO") or upper.startswith("HELO"):
                    conn.sendall(b"250-localhost Hello\r\n250-AUTH PLAIN LOGIN\r\n250 SIZE 35882577\r\n")
                elif upper.startswith("AUTH PLAIN "):
                    conn.sendall(b"235 2.7.0 Authentication successful\r\n")
                elif upper.startswith("AUTH LOGIN"):
                    conn.sendall(b"334 VXNlcm5hbWU6\r\n")
                    _read_line()
                    conn.sendall(b"334 UGFzc3dvcmQ6\r\n")
                    _read_line()
                    conn.sendall(b"235 2.7.0 Authentication successful\r\n")
                elif upper.startswith("NOOP"):
                    conn.sendall(b"250 OK\r\n")
                elif upper.startswith("MAIL FROM:"):
                    mail_from = line[10:].strip()
                    conn.sendall(b"250 OK\r\n")
                elif upper.startswith("RCPT TO:"):
                    rcpt_to.append(line[8:].strip())
                    conn.sendall(b"250 OK\r\n")
                elif upper == "DATA":
                    in_data = True
                    conn.sendall(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                elif upper == "QUIT":
                    conn.sendall(b"221 Bye\r\n")
                    break
                else:
                    conn.sendall(b"250 OK\r\n")


def _seed_company(
    db_path: str,
    *,
    company_id: str,
    company_name: str,
    email: str,
    city: str = "Bengaluru",
    industry: str = "dentist",
    subcategory: str = "Cosmetic Dental Clinic",
    lead_quality_score: int = 85,
    cde_score: Optional[float] = 78.0,
    cde_tier: str = "HIGH",
    unified_priority_score: Optional[float] = 81.5,
    priority_band: str = "HIGH",
    verification_status: str = "verified",
    bda_status: str = "COMPLETED",
    contact_person: str = "",
    contact_role: str = "",
    services: Optional[list[str]] = None,
    with_email_evidence: bool = True,
    scrape_campaign_id: str = "cmp_scrape_01",
    tenant_id: str = "default",
) -> None:
    init_db(db_path)
    conn = _get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO companies (
                    company_id, tenant_id, company_name, website,
                    industry_category, industry_subcategory, city, locality, country,
                    phone, email, contact_person, contact_role, services,
                    lead_quality_score, verification_status, cde_score, cde_tier,
                    unified_priority_score, priority_band, bda_status, cde_run_id,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'India', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                """,
                (
                    company_id,
                    tenant_id,
                    company_name,
                    f"https://{company_id}.in",
                    industry,
                    subcategory,
                    city,
                    "Indiranagar",
                    "+918012345678",
                    email,
                    contact_person,
                    contact_role,
                    json.dumps(services or ["Dental Implants", "Invisalign Aligners"]),
                    lead_quality_score,
                    verification_status,
                    cde_score,
                    cde_tier,
                    unified_priority_score,
                    priority_band,
                    bda_status,
                    f"cde_{company_id}" if bda_status == "COMPLETED" else None,
                ),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO campaign_companies (
                    campaign_id, company_id, run_id, city, locality_matched,
                    industry_category, tenant_id, discovered_at
                ) VALUES (?, ?, ?, ?, 'Indiranagar', ?, ?, datetime('now'))
                """,
                (scrape_campaign_id, company_id, scrape_campaign_id, city, industry, tenant_id),
            )
            if with_email_evidence and email:
                conn.execute(
                    """
                    INSERT INTO company_evidence (
                        company_id, field_name, field_value, source_url, evidence_excerpt,
                        retrieved_at, verification_status
                    ) VALUES (?, 'email', ?, ?, ?, datetime('now'), 'verified')
                    """,
                    (
                        company_id,
                        email.lower(),
                        f"https://{company_id}.in/contact",
                        f"Contact us at {email.lower()} for appointments in {city}.",
                    ),
                )
    finally:
        conn.close()


def _seed_cde_run(
    db_path: str,
    *,
    run_id: str,
    company_id: str,
    company_name: str,
    website: str,
    decision_makers: Optional[list[dict[str, Any]]] = None,
    conflicts: Optional[list[dict[str, Any]]] = None,
    reported_score: float = 82.0,
    reported_tier: str = "HIGH",
) -> None:
    state = {
        "company": company_name,
        "website": website,
        "company_id": company_id,
        "status": "COMPLETED",
        "stages": {
            "discovery": {
                "approved_output": {
                    "industry": "Healthcare Dental Clinic",
                    "business_model": "B2C Multi-Chair Specialty Dental Care",
                    "products": ["Clear Aligners", "3D CBCT Implantology"],
                    "claims": [
                        {
                            "id": "C1",
                            "kind": "FACT",
                            "topic": "operations",
                            "text": "Operates 3 dental chairs in Indiranagar, Bengaluru.",
                            "evidence": [{"url": f"{website}/about", "quote": "Three modern operatories in Indiranagar."}],
                        }
                    ],
                }
            },
            "research": {
                "approved_output": {
                    "claims": [
                        {
                            "id": "R1",
                            "kind": "FACT",
                            "topic": "booking",
                            "text": "Accepts online appointment inquiries on its website.",
                            "evidence": [{"url": f"{website}/book", "quote": "Book an implant consultation online."}],
                        }
                    ],
                    "opportunities": [
                        {
                            "id": "O1",
                            "title": "Automated patient recall workflows",
                            "icp_capability": "CRM follow-up reminders",
                            "fit": "STRONG",
                            "rationale": "High-value aligner leads require multi-step follow-up.",
                            "basis_claim_ids": ["C1", "R1"],
                        }
                    ],
                    "pain_points": [
                        {
                            "id": "P1",
                            "title": "Manual inquiry triage after clinic hours",
                            "rationale": "Could miss prospective cosmetic consultations.",
                            "basis_claim_ids": ["R1"],
                        }
                    ],
                    "flags": ["Chair utilization metrics not publicly disclosed."],
                }
            },
            "decision_makers": {
                "approved_output": {
                    "people": decision_makers if decision_makers is not None else [
                        {
                            "name": "Dr. Ananya Rao",
                            "title": "Founder & Chief Prosthodontist (D1)",
                            "title_conflict": False,
                            "evidence": [{"url": f"{website}/team", "quote": "Founded by Dr. Ananya Rao"}],
                        }
                    ]
                }
            },
            "qualification": {
                "approved_output": {
                    "tier": reported_tier,
                    "score": reported_score,
                    "fit_gaps": ["Exact monthly consultation volume unverified."],
                }
            },
            "verification": {
                "approved_output": {
                    "affected_claim_ids": [],
                    "items": [{"claim_id": "C1", "status": "VERIFIED"}],
                    "conflicts": conflicts or [],
                }
            },
            "reporting": {
                "approved_output": {
                    "markdown": f"# {company_name} Research Brief\nSpecializes in aligners and implantology."
                }
            },
        },
    }
    conn = _get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cde_runs (
                    run_id, company_id, company, website, status,
                    reported_score, reported_tier, state_json, updated_at
                ) VALUES (?, ?, ?, ?, 'COMPLETED', ?, ?, ?, datetime('now'))
                """,
                (run_id, company_id, company_name, website, reported_score, reported_tier, json.dumps(state)),
            )
    finally:
        conn.close()


def _create_sender(db_path: str) -> dict[str, Any]:
    return save_sender_profile(
        {
            "profile_name": "Dakini Growth Team",
            "sender_name": "Rohan Kapoor",
            "sender_email": "rohan@dakinihealthops.in",
            "company_name": "Dakini HealthOps",
            "company_website": "https://dakinihealthops.in",
            "designation": "Partnerships Lead",
            "company_description": "Patient booking & WhatsApp recall automation for specialty clinics.",
            "products_services": "Automated patient recall, after-hours inquiry triage, and consultation booking workflows",
            "usp": "Cuts missed cosmetic consultation inquiries without adding front-desk headcount.",
            "target_customer_profile": "Multi-chair dental and aesthetic clinics across Tier-1 Indian cities",
            "value_proposition": "Capture and follow up on aligner and implant consultation requests within minutes.",
            "preferred_tone": "consultative",
            "default_signature": "Best regards,\nRohan Kapoor",
            "is_default": True,
        },
        db_path=db_path,
    )


class _ScriptedLLM(LLMProvider):
    """Fake LLMProvider returning caller-supplied GeneratedEmailSections without network calls."""

    name = "mock-gemini"
    model = "gemini-test-model"

    def __init__(self, sections: Optional[GeneratedEmailSections] = None, exc: Optional[Exception] = None):
        self._sections = sections
        self._exc = exc

    def structured(self, schema, system, user, max_parse_retries: int = 1):
        if self._exc is not None:
            raise self._exc
        return self._sections

    def _complete(self, system: str, user: str) -> str:
        return "ok"

    def text(self, system, user) -> str:
        return "ok"


class TestEmailEligibility(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        init_db(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_syntax_and_placeholder_rules(self):
        ok, msg = validate_email_syntax("care@auradental.in")
        self.assertTrue(ok)
        self.assertEqual(msg, "syntax_valid_deliverability_unverified")

        for bad_addr, expected in [
            ("", "missing_email"),
            ("not-an-email", "malformed_email"),
            ("two..dots@auradental.in", "malformed_email"),
            ("banner@auradental.png", "malformed_email"),
            ("noreply@auradental.in", "non_outreach_mailbox"),
            ("contact@example.com", "placeholder_email_domain"),
        ]:
            ok_b, code_b = validate_email_syntax(bad_addr)
            self.assertFalse(ok_b, f"Expected {bad_addr} to fail validation")
            self.assertEqual(code_b, expected)

    def test_lead_eligibility_filters_and_exclusions(self):
        _seed_company(self.db_path, company_id="c_valid", company_name="Aura Dental", email="care@auradental.in")
        _seed_company(self.db_path, company_id="c_missing", company_name="No Mail Clinic", email="", with_email_evidence=False)
        _seed_company(self.db_path, company_id="c_malformed", company_name="Bad Mail", email="bad@@mail", with_email_evidence=False)
        _seed_company(self.db_path, company_id="c_noev", company_name="No Evidence", email="info@noev.in", with_email_evidence=False)
        _seed_company(self.db_path, company_id="c_unqual", company_name="Unqualified Dental", email="hi@unqual.in", cde_tier="NOT_QUALIFIED", priority_band="REJECTED")
        _seed_company(self.db_path, company_id="c_unverif", company_name="Unverified Dental", email="hi@unverif.in", verification_status="unverified")
        _seed_company(self.db_path, company_id="c_suppressed", company_name="Suppressed Clinic", email="optout@supp.in")
        _seed_company(self.db_path, company_id="c_dup", company_name="Duplicate Mail Branch", email="care@auradental.in")
        _seed_company(self.db_path, company_id="c_lowscore", company_name="Low Score", email="low@lowscore.in", lead_quality_score=25)

        add_suppression("optout@supp.in", reason="unsubscribe_link", db_path=self.db_path)

        res = query_leads_for_outreach(
            filters={"min_lead_quality_score": 50},
            include_ineligible=True,
            db_path=self.db_path,
        )
        self.assertEqual(res["eligible_count"], 1)
        self.assertEqual(res["eligible_leads"][0]["company_id"], "c_valid")
        self.assertIn("deliverability is not verified", res["eligible_leads"][0]["eligibility"]["deliverability_note"])

        reasons_by_cid = {row["company_id"]: row["eligibility"]["reasons"] for row in res["ineligible_leads"]}
        self.assertIn("missing_email", reasons_by_cid["c_missing"])
        self.assertIn("malformed_email", reasons_by_cid["c_malformed"])
        self.assertIn("missing_email_evidence", reasons_by_cid["c_noev"])
        self.assertTrue(any(r.startswith("unqualified_lead:") for r in reasons_by_cid["c_unqual"]))
        self.assertIn("unqualified_lead:verification_unverified", reasons_by_cid["c_unverif"])
        self.assertIn("suppressed_recipient", reasons_by_cid["c_suppressed"])
        self.assertIn("duplicate_recipient_in_batch", reasons_by_cid["c_dup"])
        self.assertTrue(any(r.startswith("below_min_lead_quality_score:") for r in reasons_by_cid["c_lowscore"]))


class TestPersonalizationEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        init_db(self.db_path)
        self.sender = _create_sender(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_refuses_incomplete_sender_profile(self):
        with self.assertRaises(ValueError):
            validate_sender_profile({"sender_name": "Rohan", "sender_email": "", "company_name": "Acme"})

    def test_personalization_with_cde_and_llm_mock_and_conflict_guards(self):
        _seed_company(
            self.db_path,
            company_id="c_cde",
            company_name="Indiranagar Smiles Studio",
            email="appointments@indiranagarsmiles.in",
            services=["Clear Aligners", "3D Guided Implants"],
        )
        _seed_cde_run(
            self.db_path,
            run_id="cde_run_01",
            company_id="c_cde",
            company_name="Indiranagar Smiles Studio",
            website="https://indiranagarsmiles.in",
        )

        ctx = build_personalization_context("c_cde", self.sender, db_path=self.db_path)
        self.assertTrue(ctx["cde_research"]["available"])
        self.assertTrue(ctx["decision_maker"]["verified"])
        self.assertEqual(ctx["decision_maker"]["name"], "Dr. Ananya Rao")
        self.assertEqual(ctx["decision_maker"]["role"], "Founder & Chief Prosthodontist")

        # 1. Valid LLM response passes validation
        mock_llm = _ScriptedLLM(
            sections=GeneratedEmailSections(
                subject="Clear Aligners follow-up for Indiranagar Smiles Studio",
                greeting="Hi Dr. Ananya Rao,",
                opening_observation="I saw on your Indiranagar site that Indiranagar Smiles Studio focuses on Clear Aligners and 3D CBCT Implantology.",
                business_relevance="Teams running multi-chair specialty consultations often explore ways to speed up after-hours inquiry follow-up without extra desk workload.",
                sender_value_proposition="At Dakini HealthOps, we automate patient recall and booking workflows for specialty clinics in Bengaluru.",
                call_to_action="Would a brief 10-minute walkthrough next week make sense?",
                closing="Best regards,",
                communication_angle="cde_opportunity:O1",
                personalization_explanation="Grounded in SCR-1 and CDE C1/O1.",
                cited_evidence_ids=["SCR-1", "C1"],
            )
        )
        draft_llm = generate_personalized_email(
            ctx,
            unsubscribe_url="http://127.0.0.1:8000/api/email/unsubscribe/tok1",
            llm=mock_llm,
        )
        self.assertEqual(draft_llm["personalization_context"]["generation_mode"], "llm")
        self.assertIn("Indiranagar Smiles Studio", draft_llm["subject"])
        self.assertIn("Dakini HealthOps", draft_llm["body_text"])
        self.assertIn("unsubscribe/tok1", draft_llm["body_text"])

        # 2. LLM output containing placeholder falls back safely to deterministic template
        bad_placeholder_llm = _ScriptedLLM(
            sections=GeneratedEmailSections(
                subject="Quick idea for {{company_name}}",
                greeting="Hi there,",
                opening_observation="Saw Indiranagar Smiles Studio online recently.",
                business_relevance="We help clinics convert more leads automatically.",
                sender_value_proposition="At Dakini HealthOps, we automate recall workflows.",
                call_to_action="Open to a quick chat?",
                closing="Best,",
            )
        )
        draft_fb = generate_personalized_email(
            ctx,
            unsubscribe_url="http://127.0.0.1:8000/api/email/unsubscribe/tok2",
            llm=bad_placeholder_llm,
        )
        self.assertEqual(draft_fb["personalization_context"]["generation_mode"], "deterministic_fallback")
        self.assertIn("unfilled_placeholder_detected", draft_fb["personalization_context"]["fallback_reason"])

        # 3. LLMUnavailable triggers clean deterministic fallback
        unavail_llm = _ScriptedLLM(exc=LLMUnavailable("quota exceeded"))
        draft_det = generate_personalized_email(
            ctx,
            unsubscribe_url="http://127.0.0.1:8000/api/email/unsubscribe/tok3",
            llm=unavail_llm,
        )
        self.assertEqual(draft_det["personalization_context"]["generation_mode"], "deterministic_fallback")
        self.assertIn("Indiranagar Smiles Studio", draft_det["subject"])
        self.assertIn("Hi Dr. Ananya,", draft_det["body_text"])
        # Inferred opportunities are hedged, never presented as confirmed problems
        self.assertIn("often explore", draft_det["body_text"].lower())

    def test_missing_dm_and_conflicting_research_claims(self):
        # Missing DM -> company greeting
        _seed_company(
            self.db_path,
            company_id="c_nodm",
            company_name="Koramangala Dental Care",
            email="hello@koramangala.in",
            bda_status="NONE",
            cde_score=None,
            cde_tier="",
        )
        ctx_nodm = build_personalization_context("c_nodm", self.sender, db_path=self.db_path)
        self.assertFalse(ctx_nodm["decision_maker"]["verified"])
        draft_nodm = generate_personalized_email(
            ctx_nodm,
            unsubscribe_url="http://127.0.0.1:8000/api/email/unsubscribe/tok_nodm",
            use_llm=False,
        )
        self.assertIn("Hello Koramangala Dental Care team,", draft_nodm["body_text"])
        self.assertEqual(draft_nodm["recipient_name"], "")

        # Conflicting CEO role claim -> never assert conflicted executive identity
        _seed_company(
            self.db_path,
            company_id="c_conf",
            company_name="Whitefield Ortho Clinic",
            email="desk@whitefieldortho.in",
        )
        _seed_cde_run(
            self.db_path,
            run_id="cde_conf",
            company_id="c_conf",
            company_name="Whitefield Ortho Clinic",
            website="https://whitefieldortho.in",
            decision_makers=[{"name": "Vikram Mehta", "title": "CEO (D1); Co-founder (D2)", "title_conflict": True}],
            conflicts=[{"attribute": "ceo_name", "kind": "CONFLICTING_SOURCES", "note": "Two conflicting CEO names across filings."}],
        )
        ctx_conf = build_personalization_context("c_conf", self.sender, db_path=self.db_path)
        self.assertTrue(ctx_conf["decision_maker"]["conflict_detected"])
        self.assertFalse(ctx_conf["decision_maker"]["verified"])
        draft_conf = generate_personalized_email(
            ctx_conf,
            unsubscribe_url="http://127.0.0.1:8000/api/email/unsubscribe/tok_conf",
            use_llm=False,
        )
        self.assertIn("Hello Whitefield Ortho Clinic team,", draft_conf["body_text"])
        self.assertNotIn("Vikram Mehta", draft_conf["body_text"])


class TestEmailDeliveryAndQueue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        init_db(self.db_path)
        self.sender = _create_sender(self.db_path)
        _seed_company(self.db_path, company_id="c1", company_name="Apex Dental", email="care@apexdental.in")
        _seed_company(self.db_path, company_id="c2", company_name="Bright Smile", email="team@brightsmile.in")

    def tearDown(self):
        self.tmp.cleanup()

    def _local_smtp_settings(self, port: int, daily_limit: int = 20, max_retries: int = 2) -> EmailOutreachSettings:
        return EmailOutreachSettings(
            db_path=self.db_path,
            email_provider="smtp",
            smtp_host="127.0.0.1",
            smtp_port=port,
            smtp_security="none",
            smtp_username="",
            smtp_password="",
            smtp_timeout_seconds=3.0,
            from_address="rohan@dakinihealthops.in",
            from_name="Rohan Kapoor",
            daily_limit=daily_limit,
            send_delay_seconds=0.0,
            max_retries=max_retries,
            retry_base_seconds=0.01,
            cooldown_days=30,
            public_base_url="http://127.0.0.1:8000",
            outreach_api_key="test-secret-key",
            allow_local_unauth=False,
            llm_provider="none",
            llm_model="gemini-2.5-flash",
            worker_poll_seconds=0.5,
            default_approval_mode="manual",
        )

    def test_end_to_end_generation_approval_and_real_local_smtp_delivery(self):
        smtp_srv = _LoopbackTestSMTPServer()
        smtp_srv.start()
        try:
            cfg = self._local_smtp_settings(smtp_srv.port)
            provider = SMTPProvider(cfg)
            conn_test = provider.test_connection()
            self.assertTrue(conn_test.connected)

            camp_res = create_outreach_campaign(
                {"campaign_name": "Bengaluru Dental Wave 1", "sender_profile_id": self.sender["profile_id"]},
                settings=cfg,
                db_path=self.db_path,
            )
            cid = camp_res["campaign"]["campaign_id"]

            gen_res = generate_emails_for_campaign(cid, use_llm=False, settings=cfg, db_path=self.db_path)
            self.assertEqual(gen_res["generated_count"], 2)
            msgs = gen_res["messages"]
            m1, m2 = msgs[0], msgs[1]

            # Edit first email before approval
            edited = edit_email_message_content(m1["email_id"], subject="Updated Subject for Apex", db_path=self.db_path)
            self.assertEqual(edited["subject"], "Updated Subject for Apex")

            # Reject second email, approve first email
            approve_or_reject_message(m2["email_id"], "reject", reason="Skip for wave 2", db_path=self.db_path)
            approve_or_reject_message(m1["email_id"], "approve", db_path=self.db_path)

            svc = EmailOutreachService(db_path=self.db_path, provider_override=provider, settings_factory=lambda: cfg)
            send_res = svc.start_campaign_sending(cid, process_async=False)
            self.assertEqual(send_res["queued_count"], 1)
            self.assertEqual(send_res["processed_sync"][0]["outcome"], "sent")

            # Verify actual wire MIME content delivered to local loopback SMTP server
            self.assertEqual(len(smtp_srv.received_messages), 1)
            wire = smtp_srv.received_messages[0]["raw_data"]
            self.assertIn("Updated Subject for Apex", wire)
            self.assertIn("List-Unsubscribe:", wire)

            # Duplicate outreach check now blocks creating another campaign for same company in cooldown
            followup_camp = create_outreach_campaign(
                {"campaign_name": "Duplicate Prevention Check", "sender_profile_id": self.sender["profile_id"]},
                settings=cfg,
                db_path=self.db_path,
            )
            inelig_reasons = {
                row["company_id"]: row["eligibility"]["reasons"]
                for row in followup_camp["eligibility_summary"]["ineligible_leads"]
            }
            self.assertIn(m1["company_id"], inelig_reasons)
            self.assertTrue(any(r.startswith("duplicate_recent_outreach:") for r in inelig_reasons[m1["company_id"]]))

            # Analytics and CSV export remain honest & accurate
            analytics = get_campaign_analytics(cid, db_path=self.db_path)
            self.assertEqual(analytics["emails_sent"], 1)
            self.assertEqual(analytics["emails_rejected"], 1)
            self.assertIn("does not guarantee final inbox placement", analytics["delivery_semantics_note"])
            csv_text = export_campaign_results_csv(cid, db_path=self.db_path)
            self.assertIn("Updated Subject for Apex", csv_text)
        finally:
            smtp_srv.stop()

    def test_smtp_auth_permanent_transient_and_ambiguous_outcomes(self):
        cfg = self._local_smtp_settings(port=2525, max_retries=1)

        # 1. SMTP Authentication failure -> permanent_error (0 retries)
        class _AuthFailClient:
            def ehlo(self):
                pass
            def login(self, u, p):
                raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
            def close(self):
                pass

        auth_cfg = EmailOutreachSettings(**{**cfg.__dict__, "smtp_username": "u", "smtp_password": "bad", "smtp_security": "none"})
        auth_prov = SMTPProvider(auth_cfg, smtp_factory=lambda *a, **kw: _AuthFailClient())

        # 2. Ambiguous post-DATA disconnect -> must NOT blindly retry
        class _PostDataDropClient:
            def ehlo(self):
                pass
            def send_message(self, msg, from_addr=None, to_addrs=None):
                raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed during DATA")
            def close(self):
                pass

        ambig_prov = SMTPProvider(cfg, smtp_factory=lambda *a, **kw: _PostDataDropClient())

        # 3. Transient 421 error -> schedules retry with backoff, then exhausts retries on 2nd failure
        class _TransientClient:
            def ehlo(self):
                pass
            def send_message(self, msg, from_addr=None, to_addrs=None):
                raise smtplib.SMTPDataError(421, b"4.7.0 Temporary server busy")
            def close(self):
                pass

        trans_prov = SMTPProvider(cfg, smtp_factory=lambda *a, **kw: _TransientClient())

        camp = create_outreach_campaign({"campaign_name": "Failure Modes", "sender_profile_id": self.sender["profile_id"]}, settings=cfg, db_path=self.db_path)
        cid = camp["campaign"]["campaign_id"]
        gen = generate_emails_for_campaign(cid, use_llm=False, settings=cfg, db_path=self.db_path)
        approve_or_reject_campaign_emails(cid, action="approve", db_path=self.db_path)
        enqueue_approved_messages(cid, db_path=self.db_path)

        # Process message 1 with auth failure -> permanent 'failed'
        r1 = process_one_queued_message(auth_prov, settings=cfg, db_path=self.db_path)
        self.assertEqual(r1["outcome"], "failed")
        m1_db = get_email_message(r1["email_id"], db_path=self.db_path)
        self.assertEqual(m1_db["retry_count"], 0)

        # Process message 2 with transient 421 -> 'retry_scheduled'
        r2 = process_one_queued_message(trans_prov, settings=cfg, db_path=self.db_path)
        self.assertEqual(r2["outcome"], "retry_scheduled")
        self.assertEqual(r2["retry_count"], 1)

        # Exceed max_retries (max_retries=1, retry_base_seconds=0.01 -> 2nd transient failure moves r2 to permanent 'failed')
        time.sleep(0.03)
        re2 = process_one_queued_message(trans_prov, settings=cfg, db_path=self.db_path)
        self.assertEqual(re2["email_id"], r2["email_id"])
        self.assertEqual(re2["outcome"], "failed")
        self.assertEqual(get_email_message(r2["email_id"], db_path=self.db_path)["dispatch_phase"], "retries_exhausted")

        # Ambiguous DATA disconnect on a fresh message must NOT retry automatically
        _seed_company(self.db_path, company_id="c_ambig", company_name="Ambig Dental", email="care@ambigdental.in")
        camp_amb = create_outreach_campaign(
            {"campaign_name": "Ambiguous Failure", "sender_profile_id": self.sender["profile_id"], "selected_company_ids": ["c_ambig"]},
            settings=cfg,
            db_path=self.db_path,
        )["campaign"]["campaign_id"]
        generate_emails_for_campaign(camp_amb, use_llm=False, settings=cfg, db_path=self.db_path)
        approve_or_reject_campaign_emails(camp_amb, action="approve", db_path=self.db_path)
        enqueue_approved_messages(camp_amb, db_path=self.db_path)
        r_amb = process_one_queued_message(ambig_prov, settings=cfg, db_path=self.db_path)
        self.assertEqual(r_amb["outcome"], "ambiguous")

    def test_rate_limit_pause_resume_cancel_and_restart_recovery(self):
        cfg = self._local_smtp_settings(port=2525, daily_limit=1)
        camp = create_outreach_campaign(
            {"campaign_name": "Recovery & Rate Limit", "sender_profile_id": self.sender["profile_id"]},
            settings=cfg,
            db_path=self.db_path,
        )
        cid = camp["campaign"]["campaign_id"]
        generate_emails_for_campaign(cid, use_llm=False, settings=cfg, db_path=self.db_path)
        approve_or_reject_campaign_emails(cid, action="approve", db_path=self.db_path)
        enqueue_approved_messages(cid, db_path=self.db_path)

        class _OkProvider(BaseEmailProvider):
            provider_name = "mock_ok"
            def is_configured(self): return True
            def test_connection(self, timeout_seconds=None): return ProviderTestResult(True, True, "mock_ok", "ok")
            def send_email(self, payload: OutboundEmailPayload): return ProviderSendResult("accepted", "mock_ok", "<id@test>", 250, "OK")

        # First send succeeds; second hits daily_limit=1
        res1 = process_one_queued_message(_OkProvider(), settings=cfg, db_path=self.db_path)
        self.assertEqual(res1["outcome"], "sent")
        res2 = process_one_queued_message(_OkProvider(), settings=cfg, db_path=self.db_path)
        self.assertFalse(res2["processed"])
        self.assertTrue(res2["rate_limited"])

        # Simulate crash recovery: both mid-transmit ('ambiguous') and pre-transmit ('queued')
        msgs = list_campaign_messages(cid, db_path=self.db_path)
        remaining = [m for m in msgs if m["email_id"] != res1["email_id"]][0]
        _seed_company(self.db_path, company_id="c_precrash", company_name="PreCrash Ortho", email="pre@crashortho.in")
        camp_pc = create_outreach_campaign(
            {"campaign_name": "PreCrash Recovery", "sender_profile_id": self.sender["profile_id"], "selected_company_ids": ["c_precrash"]},
            settings=cfg,
            db_path=self.db_path,
        )["campaign"]["campaign_id"]
        pre_msg = generate_emails_for_campaign(camp_pc, use_llm=False, settings=cfg, db_path=self.db_path)["messages"][0]
        conn = _get_connection(self.db_path)
        with conn:
            conn.execute(
                "UPDATE email_messages SET email_status = 'sending', dispatch_phase = 'transmitting_smtp' WHERE email_id = ?",
                (remaining["email_id"],),
            )
            conn.execute(
                "UPDATE email_messages SET email_status = 'sending', dispatch_phase = 'claimed' WHERE email_id = ?",
                (pre_msg["email_id"],),
            )
        conn.close()

        rec = recover_stale_in_flight_messages(db_path=self.db_path)
        self.assertEqual(rec["marked_ambiguous"], 1)
        self.assertEqual(rec["reset_to_queued"], 1)
        self.assertEqual(get_email_message(pre_msg["email_id"], db_path=self.db_path)["email_status"], "queued")

        # Pause -> resume -> cancel campaign
        _seed_company(self.db_path, company_id="c3", company_name="Cancel Test Dental", email="c3@canceltest.in")
        camp2 = create_outreach_campaign(
            {"campaign_name": "Lifecycle Control", "sender_profile_id": self.sender["profile_id"], "selected_company_ids": ["c3"]},
            settings=cfg,
            db_path=self.db_path,
        )["campaign"]["campaign_id"]
        generate_emails_for_campaign(camp2, use_llm=False, settings=cfg, db_path=self.db_path)
        approve_or_reject_campaign_emails(camp2, action="approve", db_path=self.db_path)
        enqueue_approved_messages(camp2, db_path=self.db_path)

        paused = pause_email_campaign(camp2, db_path=self.db_path)
        self.assertEqual(paused["status"], "paused")
        resumed = resume_email_campaign(camp2, db_path=self.db_path)
        self.assertEqual(resumed["status"], "queued")
        cancelled = cancel_email_campaign(camp2, db_path=self.db_path)
        self.assertEqual(cancelled["status"], "cancelled")
        m_c3 = list_campaign_messages(camp2, db_path=self.db_path)[0]
        self.assertEqual(m_c3["email_status"], "cancelled")


class TestAutomationFollowupsAndAPISecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        init_db(self.db_path)
        self.sender = _create_sender(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_post_scrape_automation_idempotency_and_unsubscribe_followups(self):
        _seed_company(
            self.db_path,
            company_id="c_auto",
            company_name="Lavelle Cosmetic Dentistry",
            email="frontdesk@lavelledental.in",
            scrape_campaign_id="scrape_multi_09",
        )
        save_automation_rule(
            {
                "rule_name": "Bengaluru Dental Auto Drafts",
                "enabled": True,
                "target_city": "Bengaluru",
                "target_industry": "dentist",
                "sender_profile_id": self.sender["profile_id"],
                "approval_mode": "manual",
                "auto_send_enabled": False,
            },
            db_path=self.db_path,
        )

        # Cancelled scrape campaign must NOT generate emails
        self.assertEqual(
            process_scrape_campaign_completion("scrape_multi_09", city="Bengaluru", category="dentist", was_cancelled=True, db_path=self.db_path),
            [],
        )

        # Completed scrape triggers automation once, duplicate hook is ignored
        created = process_scrape_campaign_completion("scrape_multi_09", city="Bengaluru", category="dentist", db_path=self.db_path)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["generated_count"], 1)
        dup_run = process_scrape_campaign_completion("scrape_multi_09", city="Bengaluru", category="dentist", db_path=self.db_path)
        self.assertEqual(dup_run, [])

        ecamp_id = created[0]["email_campaign_id"]
        msgs = list_campaign_messages(ecamp_id, db_path=self.db_path)
        self.assertEqual(msgs[0]["email_status"], "draft")  # Preview/approval default!

        # Mark first touch sent, schedule follow-up, prepare draft, and verify opt-out & reply detection cancellation
        class _OkProv(BaseEmailProvider):
            provider_name = "mock"
            def is_configured(self): return True
            def test_connection(self, timeout_seconds=None): return ProviderTestResult(True, True, "mock", "ok")
            def send_email(self, payload): return ProviderSendResult("accepted", "mock", "<f1@mock>", 250, "OK")

        cfg = get_email_settings(db_path=self.db_path)
        approve_or_reject_campaign_emails(ecamp_id, action="approve", db_path=self.db_path)
        enqueue_approved_messages(ecamp_id, db_path=self.db_path)
        process_one_queued_message(_OkProv(), settings=cfg, db_path=self.db_path)

        fup_res = schedule_followups_for_campaign(ecamp_id, delay_days=4, db_path=self.db_path)
        self.assertEqual(fup_res["scheduled_count"], 1)
        fid = fup_res["scheduled"][0]["followup_id"]

        prepared = prepare_followup_draft(fid, db_path=self.db_path)
        self.assertEqual(prepared["draft_email"]["approval_status"], "pending")
        self.assertEqual(list_followups(campaign_id=ecamp_id, db_path=self.db_path)[0]["status"], "ready_for_review")

        # Mark reply detected -> cancels followup
        replied = mark_reply_detected(followup_id=fid, detection_source="operator", notes="Replied asking for deck", db_path=self.db_path)
        self.assertTrue(replied["reply_detected"])
        self.assertEqual(replied["cancelled_count"], 1)
        self.assertEqual(list_followups(campaign_id=ecamp_id, db_path=self.db_path)[0]["status"], "cancelled_reply_detected")

        # Also test unsubscribe token permanently suppresses and cancels followups
        _seed_company(self.db_path, company_id="c_u", company_name="Sadashiva Smiles", email="desk@sadashiva.in", scrape_campaign_id="scrape_u")
        c_u = create_outreach_campaign({"campaign_name": "Unsub Test", "sender_profile_id": self.sender["profile_id"], "selected_company_ids": ["c_u"]}, settings=cfg, db_path=self.db_path)["campaign"]["campaign_id"]
        u_msg = generate_emails_for_campaign(c_u, use_llm=False, settings=cfg, db_path=self.db_path)["messages"][0]
        approve_or_reject_campaign_emails(c_u, action="approve", db_path=self.db_path)
        enqueue_approved_messages(c_u, db_path=self.db_path)
        process_one_queued_message(_OkProv(), settings=cfg, db_path=self.db_path)
        schedule_followups_for_campaign(c_u, db_path=self.db_path)

        unsub_out = process_unsubscribe_token(u_msg["unsubscribe_token"], db_path=self.db_path)
        self.assertTrue(unsub_out["unsubscribed"])
        self.assertIsNotNone(is_email_suppressed("desk@sadashiva.in", db_path=self.db_path))
        self.assertEqual(list_followups(campaign_id=c_u, db_path=self.db_path)[0]["status"], "cancelled_opt_out")

    def test_api_auth_protection_and_no_credential_leakage(self):
        smtp_srv = _LoopbackTestSMTPServer()
        smtp_srv.start()
        try:
            _seed_company(self.db_path, company_id="c_api", company_name="MG Road Dental", email="care@mgroaddental.in")
            cfg = EmailOutreachSettings(
                db_path=self.db_path,
                email_provider="smtp",
                smtp_host="127.0.0.1",
                smtp_port=smtp_srv.port,
                smtp_security="none",
                smtp_username="rohan@dakinihealthops.in",
                smtp_password="super-secret-smtp-password",
                smtp_timeout_seconds=3.0,
                from_address="rohan@dakinihealthops.in",
                from_name="Rohan Kapoor",
                daily_limit=10,
                send_delay_seconds=0.0,
                max_retries=1,
                retry_base_seconds=0.01,
                cooldown_days=30,
                public_base_url="http://testserver",
                outreach_api_key="my-outreach-token",
                allow_local_unauth=False,
                llm_provider="none",
                llm_model="gemini-2.5-flash",
                worker_poll_seconds=0.5,
                default_approval_mode="manual",
            )
            from fastapi import FastAPI
            test_app = FastAPI()
            svc = EmailOutreachService(db_path=self.db_path, settings_factory=lambda: cfg)
            test_app.include_router(build_email_router(svc), prefix="/api/email")
            client = TestClient(test_app)

            # Unauthorized calls fail 401 even if tenant_id query/body is supplied
            r_unauth = client.get("/api/email/config?tenant_id=default")
            self.assertEqual(r_unauth.status_code, 401)

            headers = {"X-Outreach-API-Key": "my-outreach-token"}
            r_cfg = client.get("/api/email/config", headers=headers)
            self.assertEqual(r_cfg.status_code, 200)
            cfg_body = r_cfg.text
            self.assertNotIn("super-secret-smtp-password", cfg_body)
            self.assertNotIn("my-outreach-token", cfg_body)

            # Create campaign -> generate -> approve -> test-connection -> send via API
            r_camp = client.post(
                "/api/email/campaigns",
                headers=headers,
                json={"campaign_name": "API End-to-End", "sender_profile_id": self.sender["profile_id"]},
            )
            self.assertEqual(r_camp.status_code, 200)
            cid = r_camp.json()["campaign"]["campaign_id"]

            r_gen = client.post(f"/api/email/campaigns/{cid}/generate", headers=headers, json={"use_llm": False})
            self.assertEqual(r_gen.status_code, 200)
            msg = r_gen.json()["messages"][0]

            r_app = client.post(f"/api/email/campaigns/{cid}/approve", headers=headers, json={"action": "approve"})
            self.assertEqual(r_app.status_code, 200)

            r_send = client.post(
                f"/api/email/campaigns/{cid}/send",
                headers=headers,
                json={"process_async": False},
            )
            self.assertEqual(r_send.status_code, 200)
            self.assertEqual(r_send.json()["processed_sync"][0]["outcome"], "sent")

            # Public unsubscribe link works without auth token via unguessable message token
            r_unsub = client.get(f"/api/email/unsubscribe/{msg['unsubscribe_token']}")
            self.assertEqual(r_unsub.status_code, 200)
            self.assertIn("Unsubscribed", r_unsub.text)
        finally:
            smtp_srv.stop()

    def test_main_app_mounts_outreach_routes_and_static_assets(self):
        client = TestClient(main_app)
        res_html = client.get("/")
        self.assertEqual(res_html.status_code, 200)
        self.assertIn("email_outreach.js", res_html.text)
        self.assertIn("Email Outreach", res_html.text)

        res_js = client.get("/static/email_outreach.js")
        self.assertEqual(res_js.status_code, 200)

        res_cde = client.get("/cde")
        self.assertEqual(res_cde.status_code, 200)

        res_cfg = client.get("/api/email/config")
        self.assertEqual(res_cfg.status_code, 200)
        self.assertIn("provider", res_cfg.json())

    def test_empty_eligible_list_and_partial_queue_failures(self):
        cfg = get_email_settings(db_path=self.db_path)
        camp_empty = create_outreach_campaign(
            {
                "campaign_name": "No Matching Leads",
                "sender_profile_id": self.sender["profile_id"],
                "target_city": "NonexistentCity",
            },
            settings=cfg,
            db_path=self.db_path,
        )
        cid_empty = camp_empty["campaign"]["campaign_id"]
        gen_empty = generate_emails_for_campaign(cid_empty, use_llm=False, settings=cfg, db_path=self.db_path)
        self.assertEqual(gen_empty["generated_count"], 0)
        self.assertEqual(gen_empty["campaign"]["status"], "draft")

        # Partial failure: one valid recipient accepted, second refused permanently
        _seed_company(self.db_path, company_id="c_ok_p", company_name="Valid Ortho", email="ok@validortho.in")
        _seed_company(self.db_path, company_id="c_bad_p", company_name="HardFail Ortho", email="hardfail@bounceortho.in")
        camp_p = create_outreach_campaign(
            {"campaign_name": "Partial Fail Batch", "sender_profile_id": self.sender["profile_id"]},
            settings=cfg,
            db_path=self.db_path,
        )["campaign"]["campaign_id"]
        generate_emails_for_campaign(camp_p, use_llm=False, settings=cfg, db_path=self.db_path)
        approve_or_reject_campaign_emails(camp_p, action="approve", db_path=self.db_path)
        enqueue_approved_messages(camp_p, db_path=self.db_path)

        class _PartialFailProvider(BaseEmailProvider):
            provider_name = "mock_partial"
            def is_configured(self): return True
            def test_connection(self, timeout_seconds=None): return ProviderTestResult(True, True, "mock_partial", "ok")
            def send_email(self, payload: OutboundEmailPayload):
                if "bounceortho" in payload.to_email:
                    return ProviderSendResult("permanent_error", "mock_partial", smtp_code=550, error_message="550 5.1.1 User unknown")
                return ProviderSendResult("accepted", "mock_partial", "<ok@partial>", 250, "OK")

        r_a = process_one_queued_message(_PartialFailProvider(), settings=cfg, db_path=self.db_path)
        r_b = process_one_queued_message(_PartialFailProvider(), settings=cfg, db_path=self.db_path)
        outcomes = {r_a["outcome"], r_b["outcome"]}
        self.assertEqual(outcomes, {"sent", "failed"})

        analytics = get_campaign_analytics(camp_p, db_path=self.db_path)
        self.assertEqual(analytics["emails_sent"], 1)
        self.assertEqual(analytics["emails_failed"], 1)

    def test_single_city_and_multi_locality_orchestrators_fire_completion_hooks(self):
        import app.services.orchestrator as orch
        import app.services.persistence as persist

        hooks_fired: list[dict[str, Any]] = []

        def _fake_hook(**kwargs):
            hooks_fired.append(kwargs)

        with patch.object(orch.PublicWebDiscoveryGateway, "run_discovery", return_value=[]), \
             patch.object(orch, "create_research_run", side_effect=lambda *a, **kw: persist.create_research_run(*a, db_path=self.db_path, **kw)), \
             patch.object(orch, "update_research_run", side_effect=lambda *a, **kw: persist.update_research_run(*a, db_path=self.db_path, **kw)), \
             patch.object(orch, "save_companies_batch", side_effect=lambda recs, **kw: persist.save_companies_batch(recs, db_path=self.db_path, **kw)), \
             patch.object(orch, "link_campaign_companies", side_effect=lambda *a, **kw: persist.link_campaign_companies(*a, db_path=self.db_path, **kw)), \
             patch.object(orch, "save_checkpoint", side_effect=lambda *a, **kw: 0), \
             patch.object(orch, "get_latest_checkpoint", side_effect=lambda *a, **kw: None), \
             patch.object(orch, "export_csv", return_value=os.path.join(self.tmp.name, "out.csv")), \
             patch.object(orch, "export_discovery_csv", return_value=os.path.join(self.tmp.name, "disc.csv")), \
             patch("app.email_outreach.email_campaign.schedule_scrape_completion_hook", side_effect=_fake_hook):
            res_single = orch.execute_autonomous_run(
                city="Bengaluru",
                category="Dentist",
                limit=5,
                include_seeds=False,
                campaign_id="cmp_single_test",
            )
            self.assertEqual(res_single["campaign_id"], "cmp_single_test")

            res_multi = orch.execute_multi_locality_campaign(
                city="Bengaluru",
                category="Dentist",
                target_limit=5,
                campaign_id="cmp_multi_test",
            )
            self.assertEqual(res_multi["campaign_id"], "cmp_multi_test")

        self.assertEqual(len(hooks_fired), 2)
        self.assertEqual(hooks_fired[0]["scrape_campaign_id"], "cmp_single_test")
        self.assertEqual(hooks_fired[1]["scrape_campaign_id"], "cmp_multi_test")

        # Verify multi-locality orchestrator reliably updated research_runs execution_status='completed'
        conn = _get_connection(self.db_path)
        row = conn.execute("SELECT execution_status FROM research_runs WHERE run_id = ?", ("cmp_multi_test",)).fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(row["execution_status"], "completed")


if __name__ == "__main__":
    unittest.main()
