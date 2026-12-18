"""Deterministic evidence-grounded email template builder & text/HTML formatter."""
from __future__ import annotations

import html
from typing import Any

from .models import GeneratedEmailSections


_HONORIFICS = {"dr", "mr", "ms", "mrs", "prof", "sir"}


def extract_greeting_name(full_name: str) -> str:
    """Return natural conversational greeting name, keeping honorific + first name together."""
    parts = [p for p in (full_name or "").strip().split() if p]
    if not parts:
        return ""
    if parts[0].rstrip(".").lower() in _HONORIFICS and len(parts) >= 2:
        return f"{parts[0]} {parts[1]}"
    return parts[0]


def format_sender_signature(sender: dict[str, Any]) -> str:
    """Build honest sender signature from verified sender profile fields."""
    custom_sig = str(sender.get("default_signature") or "").strip()
    if custom_sig:
        return custom_sig
    lines = [str(sender.get("sender_name") or "").strip()]
    role_company = " · ".join(
        p for p in [
            str(sender.get("designation") or "").strip(),
            str(sender.get("company_name") or "").strip(),
        ] if p
    )
    if role_company:
        lines.append(role_company)
    if sender.get("company_website"):
        lines.append(str(sender["company_website"]).strip())
    if sender.get("sender_email"):
        lines.append(str(sender["sender_email"]).strip())
    return "\n".join(line for line in lines if line)


def compose_email_bodies(
    sections: GeneratedEmailSections,
    sender: dict[str, Any],
    recipient_company: str,
    unsubscribe_url: str,
    include_unsubscribe: bool = True,
) -> tuple[str, str]:
    """Assemble plain-text and clean HTML bodies with sender ID and opt-out footer."""
    sig = format_sender_signature(sender)
    sender_co = str(sender.get("company_name") or "").strip()
    sender_web = str(sender.get("company_website") or "").strip()
    sender_id_line = f"Sent by {sender_co}" + (f" ({sender_web})" if sender_web else "")

    closing_line = sections.closing.strip()
    sig_lower = sig.lstrip().lower()
    has_signoff = sig_lower.startswith(("best", "warm", "kind", "sincerely", "regards", "cheers", "thanks"))
    signoff_text = sig if (has_signoff or not closing_line) else f"{closing_line}\n{sig}"

    paragraphs = [
        sections.greeting.strip(),
        sections.opening_observation.strip(),
        sections.business_relevance.strip(),
        sections.sender_value_proposition.strip(),
        sections.call_to_action.strip(),
        signoff_text,
    ]
    if include_unsubscribe and unsubscribe_url:
        footer = (
            "---\n"
            f"{sender_id_line}. Reaching out regarding {recipient_company}'s public business profile.\n"
            f"Prefer not to receive further emails? Opt out here: {unsubscribe_url}"
        )
        paragraphs.append(footer)

    body_text = "\n\n".join(p for p in paragraphs if p)

    html_parts = [
        f"<p>{html.escape(sections.greeting.strip())}</p>",
        f"<p>{html.escape(sections.opening_observation.strip())}</p>",
        f"<p>{html.escape(sections.business_relevance.strip())}</p>",
        f"<p>{html.escape(sections.sender_value_proposition.strip())}</p>",
        f"<p>{html.escape(sections.call_to_action.strip())}</p>",
        (
            "<p>" + "<br/>".join(html.escape(l) for l in sig.splitlines()) + "</p>"
            if (has_signoff or not closing_line)
            else "<p>" + html.escape(closing_line) + "<br/>" + "<br/>".join(html.escape(l) for l in sig.splitlines()) + "</p>"
        ),
    ]
    if include_unsubscribe and unsubscribe_url:
        html_parts.append(
            "<hr style='border:none;border-top:1px solid #e2e8f0;margin:16px 0;'/>"
            "<p style='font-size:12px;color:#64748b;'>"
            f"{html.escape(sender_id_line)}. Reaching out regarding {html.escape(recipient_company)}'s public business profile.<br/>"
            f"Prefer not to receive further emails? <a href='{html.escape(unsubscribe_url)}'>Unsubscribe</a>."
            "</p>"
        )
    body_html = "<div style='font-family:sans-serif;font-size:14px;line-height:1.6;color:#0f172a;'>" + "".join(html_parts) + "</div>"
    return body_text, body_html


def generate_deterministic_email(context: dict[str, Any]) -> GeneratedEmailSections:
    """Deterministic fallback generator grounded strictly in scraper + CDE evidence."""
    comp = context["company"]
    dm = context["decision_maker"]
    cde = context["cde_research"]
    sender = context["sender"]
    offerings = context.get("offerings_observed") or []
    citations = context.get("evidence_citations") or []

    cname = comp.get("company_name") or "your team"
    city = comp.get("city") or ""
    locality = comp.get("locality") or ""
    loc_phrase = f"{locality}, {city}".strip(", ") if locality and city else (city or "your region")
    industry = comp.get("industry_subcategory") or comp.get("industry_category") or cde.get("industry") or "B2B services"
    tone = (sender.get("preferred_tone") or "professional").strip().lower()

    # 1. Greeting: verified DM only if non-conflicted; otherwise company-level greeting
    if dm.get("verified") and dm.get("name") and not dm.get("conflict_detected"):
        short_name = extract_greeting_name(dm["name"])
        greeting = f"Hi {short_name}," if tone in ("friendly_b2b", "conversational", "consultative") else f"Hello {dm['name']},"
    else:
        greeting = f"Hello {cname} team,"

    # 2. Opening observation grounded in retrieved evidence
    top_offerings = ", ".join(offerings[:3])
    if top_offerings and city:
        opening = (
            f"I came across {cname}'s profile in {loc_phrase} and noticed your focus on {top_offerings}."
        )
    elif top_offerings:
        opening = (
            f"I reviewed {cname}'s work across {top_offerings} in the {industry} space."
        )
    elif city:
        opening = (
            f"I noticed {cname}'s presence in {loc_phrase} within {industry}."
        )
    else:
        opening = (
            f"I came across {cname}'s public business profile in {industry}."
        )

    # 3. Business relevance: hedge any CDE inferences cleanly, never state them as proven facts
    inferred_opps = cde.get("inferred_opportunities") or []
    inferred_pains = cde.get("inferred_pain_points") or []
    promoted = sender.get("promoted_offering") or sender.get("products_services") or "our solutions"

    if inferred_opps:
        opp = inferred_opps[0]
        opp_cap = opp.get("icp_capability") or promoted
        business_relevance = (
            f"Based on your published {offerings[0] if offerings else industry} offerings, teams with a similar profile "
            f"often explore ways to streamline {opp_cap.lower()}—particularly if scaling multi-client or regional operations."
        )
        angle = f"CDE-informed exploratory angle ({opp.get('id', 'OPP')}: {opp.get('title', opp_cap)})"
    elif inferred_pains:
        pain = inferred_pains[0]
        business_relevance = (
            f"Firms operating in {industry} with active inbound contact channels often evaluate lighter workflows "
            f"around {pain.get('title', 'lead qualification and coordination').lower()}, depending on their current internal stack."
        )
        angle = f"Hedged operational efficiency angle ({pain.get('id', 'PAIN')})"
    else:
        business_relevance = (
            f"Because {cname} is active in {industry}"
            + (f" in {city}" if city else "")
            + f", we wanted to share how {sender['company_name']} supports similar {industry.lower()} teams."
        )
        angle = f"Scraper-grounded industry & location relevance ({industry}, {loc_phrase})"

    # 4. Sender value proposition (exclusively from sender profile / campaign config)
    val_prop = (sender.get("value_proposition") or "").strip()
    usp = (sender.get("usp") or "").strip()
    if val_prop and usp and usp.lower() not in val_prop.lower():
        sender_vp = f"At {sender['company_name']}, we offer {promoted}—{val_prop.rstrip('.')} ({usp.rstrip('.')})."
    elif val_prop:
        sender_vp = f"At {sender['company_name']}, our {promoted} helps teams {val_prop[0].lower() + val_prop[1:] if len(val_prop) > 1 and not val_prop.startswith(sender['company_name']) else val_prop}"
    else:
        sender_vp = f"At {sender['company_name']}, we provide {promoted} tailored for {sender.get('target_customer_profile') or 'B2B teams'}."

    # 5. Call to action & closing
    cta = (sender.get("call_to_action") or "").strip() or (
        "Would you be open to a brief 15-minute conversation next week to see if this aligns with your current priorities?"
    )
    closing = "Best regards," if tone in ("professional", "concise_executive", "direct") else "Warm regards,"

    # 6. Personalized subject line
    subject_focus = offerings[0] if offerings else industry
    if city:
        subject = f"{sender['company_name']} x {cname} — {subject_focus} in {city}"
    else:
        subject = f"{sender['company_name']} x {cname} — quick note on {subject_focus}"
    if len(subject) > 110:
        subject = f"Idea for {cname}: {subject_focus}"[:110]

    cited_ids = [c.get("source_id", "") for c in citations[:4] if c.get("source_id")]
    conflict_note = ""
    if dm.get("conflict_detected") or cde.get("conflicts"):
        conflict_note = " Unresolved source conflicts detected in CDE; avoided asserting conflicted role claims and used neutral addressing."

    explanation = (
        f"Mode: deterministic template. Used {len(citations)} evidence item(s) "
        f"({', '.join(cited_ids) if cited_ids else 'company profile fields'}) for {cname} ({loc_phrase}). "
        f"Angle: {angle}. Promoted offering: {promoted}."
        f"{conflict_note}"
    )

    return GeneratedEmailSections(
        subject=subject,
        greeting=greeting,
        opening_observation=opening,
        business_relevance=business_relevance,
        sender_value_proposition=sender_vp,
        call_to_action=cta,
        closing=closing,
        communication_angle=angle,
        personalization_explanation=explanation,
        cited_evidence_ids=cited_ids,
    )
