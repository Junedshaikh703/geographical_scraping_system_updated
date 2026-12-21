"""AI-Powered Email Generation Engine reusing app.cde.llm with deterministic fallback."""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional

from app.cde.config import Settings as CDESettings
from app.cde.llm import LLMProvider, LLMUnavailable, NullProvider, get_llm
from app.logging_config import log_execution

email_gen_logger = logging.getLogger("dakini.email.generator")

from .config import EmailOutreachSettings, get_email_settings
from .email_templates import compose_email_bodies, generate_deterministic_email
from .models import GeneratedEmailSections

UNSAFE_PLACEHOLDER_RE = re.compile(r"(\{\{.*?\}\}|\[company|\[name|\[insert|\[your|\btbd\b)", re.I)
ABSOLUTE_HYPE_RE = re.compile(
    r"\b(guaranteed|100% certain|we know you are struggling|your current vendor is failing|act now|limited time offer)\b",
    re.I,
)


def resolve_email_llm(settings: Optional[EmailOutreachSettings] = None) -> LLMProvider:
    """Resolve an LLMProvider reusing app/cde/llm.py without introducing extra AI dependencies."""
    cfg = settings or get_email_settings()
    prov_name = (cfg.llm_provider or "auto").strip().lower()
    cde_settings = CDESettings()

    if prov_name == "none":
        return NullProvider()

    if prov_name == "auto":
        key = (os.getenv("GEMINI_API_KEY") or cde_settings.gemini_api_key or "").strip()
        if not key or key == "your-gemini-api-key-here":
            return NullProvider()
        prov_name = "gemini"

    override_settings = cde_settings.model_copy(
        update={
            "llm_provider": prov_name,
            "llm_model": cfg.llm_model or cde_settings.llm_model,
            "gemini_api_key": (os.getenv("GEMINI_API_KEY") or cde_settings.gemini_api_key or None),
        }
    )
    try:
        return get_llm(override_settings)
    except LLMUnavailable:
        return NullProvider()


def _validate_generated_sections(
    sections: GeneratedEmailSections,
    context: dict[str, Any],
) -> tuple[bool, str]:
    """Validate LLM-generated draft against anti-hallucination, tone, and conflict safety rules."""
    combined = " ".join([
        sections.subject,
        sections.greeting,
        sections.opening_observation,
        sections.business_relevance,
        sections.sender_value_proposition,
        sections.call_to_action,
    ])
    if UNSAFE_PLACEHOLDER_RE.search(combined):
        return False, "unfilled_placeholder_detected"
    if ABSOLUTE_HYPE_RE.search(combined):
        return False, "exaggerated_or_ungrounded_claim"

    dm = context["decision_maker"]
    # If decision maker is unverified or conflicted, greeting must NOT invent a personal first-name greeting
    if (not dm.get("verified") or dm.get("conflict_detected")) and not any(
        tok in sections.greeting.lower()
        for tok in ("team", "hello", "hi there", context["company"].get("company_name", "").lower()[:10])
    ):
        return False, "unverified_personal_greeting"

    # Must mention either the recipient company name or its offerings in subject/opening
    comp_name = (context["company"].get("company_name") or "").strip().lower()
    if comp_name and comp_name not in combined.lower():
        return False, "missing_company_context"

    sender_co = (context["sender"].get("company_name") or "").strip().lower()
    if sender_co and sender_co not in sections.sender_value_proposition.lower():
        return False, "missing_sender_context"

    return True, "ok"


def generate_personalized_email(
    context: dict[str, Any],
    *,
    unsubscribe_url: str,
    include_unsubscribe: bool = True,
    use_llm: Optional[bool] = None,
    llm: Optional[LLMProvider] = None,
    settings: Optional[EmailOutreachSettings] = None,
) -> dict[str, Any]:
    """Generate an evidence-grounded personalized email draft using LLM or deterministic fallback."""
    cfg = settings or get_email_settings()
    resolved_llm = llm if llm is not None else (NullProvider() if use_llm is False else resolve_email_llm(cfg))
    should_use_llm = (use_llm is not False) and not isinstance(resolved_llm, NullProvider)

    generation_mode = "deterministic_fallback"
    fallback_reason = "llm_disabled_or_not_configured"
    model_used = "deterministic-template-v1"
    sections: Optional[GeneratedEmailSections] = None

    if should_use_llm:
        comp = context["company"]
        dm = context["decision_maker"]
        cde = context["cde_research"]
        sender = context["sender"]
        citations = context.get("evidence_citations") or []

        evidence_lines = [
            f"[{c['source_id']}] ({c['source_type']} / {c['field_name']}): {c['quote']}"
            for c in citations[:8]
        ]
        opp_lines = [
            f"[{o['id']}] {o['title']} ({o['fit']} fit, inference only): {o['rationale']}"
            for o in (cde.get("inferred_opportunities") or [])[:3]
        ]
        conflict_lines = [
            f"{c['attribute']}: {c['note']}"
            for c in (cde.get("conflicts") or [])
        ]

        sys_prompt = (
            "You are a thoughtful B2B outbound strategist writing a concise, natural, honest first-touch email.\n"
            "STRICT RULES:\n"
            "1. Ground every observation about the target company ONLY in the supplied evidence.\n"
            "2. Never present inferred opportunities or pain points as established facts or known problems; hedge appropriately (e.g. 'teams with a similar focus often explore...').\n"
            "3. Never invent sender capabilities, metrics, statistics, case studies, or personal recipient names.\n"
            "4. If decision_maker.verified is false or decision_maker.conflict_detected is true, use a company-level greeting (e.g. 'Hello <Company> team,') and do NOT assert conflicted executive titles.\n"
            "5. Avoid generic mass-email spam, exaggerated claims, fake familiarity, and placeholders.\n"
            "6. Mention the sender's actual company_name in sender_value_proposition and the recipient company_name in the email."
        )
        prompt_payload = {
            "recipient_company": {
                "name": comp.get("company_name"),
                "industry": comp.get("industry_subcategory") or comp.get("industry_category"),
                "city": comp.get("city"),
                "locality": comp.get("locality"),
                "website": comp.get("website"),
                "services_observed": context.get("offerings_observed", []),
                "cde_business_model": cde.get("business_model", ""),
            },
            "decision_maker": dm,
            "verified_evidence": evidence_lines,
            "inferred_opportunities_hedged": opp_lines,
            "conflicts_and_uncertainties": conflict_lines + (cde.get("uncertainties") or [])[:3],
            "sender_business": {
                "sender_name": sender.get("sender_name"),
                "designation": sender.get("designation"),
                "company_name": sender.get("company_name"),
                "company_description": sender.get("company_description"),
                "promoted_offering": sender.get("promoted_offering"),
                "value_proposition": sender.get("value_proposition"),
                "usp": sender.get("usp"),
                "preferred_tone": sender.get("preferred_tone"),
                "call_to_action": sender.get("call_to_action"),
            },
        }
        user_prompt = (
            "Write a concise, personalized B2B outreach email from the following verified JSON context:\n"
            + json.dumps(prompt_payload, ensure_ascii=False)
        )

        try:
            candidate = resolved_llm.structured(GeneratedEmailSections, sys_prompt, user_prompt, max_parse_retries=1)
            ok, reason = _validate_generated_sections(candidate, context)
            if ok:
                sections = candidate
                generation_mode = "llm"
                fallback_reason = ""
                model_used = getattr(resolved_llm, "model", None) or getattr(resolved_llm, "name", "llm")
            else:
                fallback_reason = f"llm_validation_rejected:{reason}"
        except LLMUnavailable as exc:
            fallback_reason = f"llm_unavailable:{exc}"
        except Exception as exc:
            fallback_reason = f"llm_error:{exc}"

    if sections is None:
        sections = generate_deterministic_email(context)
        if fallback_reason and fallback_reason not in sections.personalization_explanation:
            sections.personalization_explanation += f" (Fallback reason: {fallback_reason})"

    log_execution(
        email_gen_logger,
        "EMAIL_GENERATION_COMPLETE",
        f"Email draft generated for {context['company'].get('company_name', '')} via {generation_mode}",
        level=logging.WARNING if generation_mode != "llm" and should_use_llm else logging.INFO,
        company=context["company"].get("company_name", ""),
        generation_mode=generation_mode,
        model_used=model_used,
        fallback_reason=fallback_reason,
    )

    body_text, body_html = compose_email_bodies(
        sections=sections,
        sender=context["sender"],
        recipient_company=context["company"].get("company_name", ""),
        unsubscribe_url=unsubscribe_url,
        include_unsubscribe=include_unsubscribe,
    )

    personalization_context = {
        "generation_mode": generation_mode,
        "model_used": model_used,
        "fallback_reason": fallback_reason,
        "communication_angle": sections.communication_angle,
        "personalization_explanation": sections.personalization_explanation,
        "cited_evidence_ids": sections.cited_evidence_ids,
        "sections": sections.model_dump(),
        "decision_maker": context["decision_maker"],
        "offerings_observed": context.get("offerings_observed", []),
        "cde_available": context["cde_research"]["available"],
        "cde_score": context["cde_research"]["cde_score"],
        "cde_tier": context["cde_research"]["cde_tier"],
        "conflicts_and_uncertainties": context["cde_research"]["conflicts"] + context["cde_research"]["uncertainties"],
        "sender_snapshot": {
            "sender_name": context["sender"]["sender_name"],
            "sender_email": context["sender"]["sender_email"],
            "company_name": context["sender"]["company_name"],
            "promoted_offering": context["sender"]["promoted_offering"],
            "preferred_tone": context["sender"]["preferred_tone"],
        },
    }

    return {
        "subject": sections.subject,
        "body_text": body_text,
        "body_html": body_html,
        "recipient_name": context["decision_maker"]["name"] if context["decision_maker"]["verified"] else "",
        "recipient_role": context["decision_maker"]["role"] if context["decision_maker"]["verified"] else "",
        "recipient_company": context["company"].get("company_name", ""),
        "cde_run_id": context["cde_research"].get("cde_run_id", ""),
        "personalization_context": personalization_context,
        "evidence_references": context.get("evidence_citations", []),
    }
