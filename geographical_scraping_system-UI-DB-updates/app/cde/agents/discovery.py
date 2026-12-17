"""Stage 1: Company Discovery Agent."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from app.config import get_industry_config

from ..icp import GENERAL_ICP_CAPABILITIES, GENERAL_RULES, is_sarvam_target, resolve_icp_profile
from ..schemas import Claim, DiscoveryOutput, Issue, Opportunity
from .base import AgentContext, WorkingAgent
from .extract import (
    GENERAL_REQUIRED_TOPICS,
    GENERAL_TOPICS,
    REQUIRED_TOPICS,
    build_pool,
    run_rules,
    select,
    to_opportunity,
)

PRODUCT_NAMES = ["Voice Agents", "Studio", "Arya", "Doc Agents", "Content Studio", "Token Factory", "Document AI",
                 "Work Agents", "Coding Agents", "Sarvam Edge", "Model Training", "Sarvam Vision", "Prism"]

GENERAL_OFFERING_CANDIDATES = [
    "Digital Marketing", "Search Engine Optimization", "SEO", "Performance Marketing", "PPC",
    "Social Media Marketing", "Content Marketing", "Branding", "Web Development", "Lead Generation",
    "Email Marketing", "Marketing Automation", "Media Buying", "Influencer Marketing",
    "Software Development", "Cloud Services", "AI Solutions", "Consulting", "Analytics",
    "Healthcare", "Real Estate", "E-commerce", "Mobile App Development", "UI/UX Design",
]


def domain(url: str) -> str:
    return urlparse(url if "//" in url else "//" + url).netloc.lower().removeprefix("www.")


def drop_flagged(claims: list[Claim], feedback: list[Issue]) -> list[Claim]:
    bad = {i.claim_id for i in feedback if i.claim_id and i.code in {"UNSUPPORTED_CLAIM", "UNSUPPORTED_QUOTE", "URL_MISMATCH", "UNKNOWN_SOURCE", "LLM_SEMANTIC_UNSUPPORTED"}}
    sem_msgs = [(i.message or "").lower() for i in feedback if i.code == "LLM_SEMANTIC_UNSUPPORTED" and i.message]
    out: list[Claim] = []
    for c in claims:
        if c.id in bad:
            continue
        if sem_msgs and any(c.id.lower() in m or (len(c.text) >= 18 and c.text[:40].lower() in m) for m in sem_msgs):
            continue
        out.append(c)
    return out


class DiscoveryAgent(WorkingAgent):
    name, stage = "company_discovery_agent", "discovery"

    def run(self, ctx: AgentContext, feedback: list[Issue]) -> DiscoveryOutput:
        if is_sarvam_target(ctx.company, ctx.website):
            return self._run_sarvam(ctx, feedback)
        return self._run_general(ctx, feedback)

    def _run_sarvam(self, ctx: AgentContext, feedback: list[Issue]) -> DiscoveryOutput:
        site = domain(ctx.website)
        official = [d for d in ctx.store.official() if domain(d.url).endswith(site)]
        official_store = ctx.store.restricted({d.source_id for d in official})
        missing: list[str] = []
        if not official:
            missing.append(f"No official-domain source ({site}) could be retrieved; company identity cannot be confirmed from its own site.")
        pool = build_pool(official_store)
        claims = select(pool, official_store, ctx.settings.max_claims_per_topic)

        def first(topic_pat: str) -> str:
            hit = next((c.text for c in sorted(pool, key=lambda c: c.id) if re.search(topic_pat, c.text)), None)
            return hit or "UNKNOWN"

        industry = first(r"Indian company building")

        def distinct(pat: str, n: int) -> list[str]:
            seen, out = set(), []
            for c in sorted(pool, key=lambda c: c.id):
                if re.search(pat, c.text) and c.text not in seen:
                    seen.add(c.text)
                    out.append(c.text)
            return out[:n]

        apps = distinct(r"^Arya is|^Voice Agents are", 2)
        apis = distinct(r"priced at", 2)
        parts = ([f"Enterprise applications: {' / '.join(apps)}"] if apps else []) + ([f"Usage-priced APIs: {' / '.join(apis)}"] if apis else [])
        business_model = " | ".join(parts) or "UNKNOWN"

        text_all = " ".join(c.text for c in pool)
        products = [p for p in PRODUCT_NAMES if re.search(rf"\b{re.escape(p)}\b", text_all)]

        fired = run_rules(pool, ("opportunity",))
        opps = [to_opportunity(r, b) for r, b in fired]
        have = {c.id for c in claims}
        for _, basis in fired:
            for bid in basis:
                if bid not in have:
                    claims.append(next(c for c in pool if c.id == bid))
                    have.add(bid)
        for t in REQUIRED_TOPICS:
            if not any(c.topic == t for c in claims):
                missing.append(f"No official-source evidence retrieved for topic: {t}")
        claims = drop_flagged(claims, feedback)
        return DiscoveryOutput(
            company_name=ctx.company, official_website=ctx.website, industry=industry, business_model=business_model,
            claims=claims, products=products, opportunities=opps, missing_information=missing,
            sources_used=sorted({c.evidence[0].source_id for c in claims}))

    def _run_general(self, ctx: AgentContext, feedback: list[Issue]) -> DiscoveryOutput:
        site = domain(ctx.website)
        official = [d for d in ctx.store.official() if not site or domain(d.url).endswith(site)]
        official_store = ctx.store.restricted({d.source_id for d in official})
        missing: list[str] = []
        if not official:
            missing.append(f"No official-domain source ({site}) could be retrieved; company identity cannot be confirmed from its own site.")

        pool = build_pool(official_store, topics=GENERAL_TOPICS, ensure_nonempty=True)
        claims = select(pool, official_store, ctx.settings.max_claims_per_topic, topics=GENERAL_TOPICS)

        # Derive industry & business model from official text + Dakini/Campaign context
        profile, dyn_rules, _ = resolve_icp_profile(
            company=ctx.company,
            website=ctx.website,
            industry=ctx.industry,
            city=ctx.city,
            icp_override=ctx.icp_profile or None,
        )
        all_official_text = " ".join(d.text for d in official)
        ind_cfg = get_industry_config(profile.industry_category or ctx.industry or "Digital Marketing")
        matched_keywords = [kw for kw in ind_cfg.get("keywords", []) if re.search(rf"\b{re.escape(kw)}\b", all_official_text, re.I)]
        if ctx.industry or profile.industry_category:
            industry = ctx.industry or profile.industry_category
        elif matched_keywords:
            industry = f"B2B Services ({', '.join(matched_keywords[:3])})"
        elif official:
            industry = "B2B Services / Commercial Enterprise"
        else:
            industry = "UNKNOWN"

        svc_claims = [c.text for c in claims if c.topic in ("products_services", "company_background")]
        if svc_claims:
            business_model = " | ".join(svc_claims[:2])[:320]
        elif official:
            business_model = f"B2B commercial operations via {ctx.website}"
        else:
            business_model = "UNKNOWN"

        # Extract offerings/products verbatim from official text so every item passes UNSUPPORTED_PRODUCT
        candidate_terms = list(dict.fromkeys(
            list(profile.target_offerings or [])
            + list(profile.required_signals or [])
            + list(ind_cfg.get("subcategories", []))
            + list(ind_cfg.get("service_terms", []))
            + GENERAL_OFFERING_CANDIDATES
        ))
        products: list[str] = []
        for term in candidate_terms:
            if len(term) < 2:
                continue
            m = re.search(rf"\b{re.escape(term)}\b", all_official_text, re.I)
            if m:
                exact_tok = m.group(0)
                if exact_tok.lower() not in {p.lower() for p in products}:
                    products.append(exact_tok)
            if len(products) >= 8:
                break
        if len(products) < 2 and all_official_text:
            # Fallback to recurring domain-present nouns if specialized catalog keywords weren't matched
            for tok in re.findall(r"\b[A-Z][a-zA-Z]{3,18}\b", all_official_text):
                if tok.lower() not in {"home", "about", "contact", "india", "copyright", "privacy", "terms", "read", "more", "view", "click"}:
                    if tok.lower() not in {p.lower() for p in products}:
                        products.append(tok)
                    if len(products) >= 3:
                        break

        fired = run_rules(pool, ("opportunity",), rules=dyn_rules)
        opps = [to_opportunity(r, b) for r, b in fired]
        have = {c.id for c in claims}
        for _, basis in fired:
            for bid in basis:
                if bid not in have:
                    claims.append(next(c for c in pool if c.id == bid))
                    have.add(bid)

        if not opps and claims:
            opps = [
                Opportunity(
                    id="OPP-G0",
                    title="Baseline B2B workflow & CRM enablement evaluation",
                    icp_capability=GENERAL_ICP_CAPABILITIES[0],
                    fit="WEAK",
                    rationale=f"Official pages show active commercial operations for {ctx.company}, which may warrant exploratory discovery around workflow and CRM tooling.",
                    basis_claim_ids=[claims[0].id],
                    counter_considerations="Public pages provide only surface context; no explicit buyer need or external vendor intent is observed.",
                )
            ]

        for t in GENERAL_REQUIRED_TOPICS:
            if not any(c.topic == t for c in claims):
                missing.append(f"No official-source evidence retrieved for topic: {t}")
        claims = drop_flagged(claims, feedback)
        return DiscoveryOutput(
            company_name=ctx.company, official_website=ctx.website, industry=industry, business_model=business_model,
            claims=claims, products=products, opportunities=opps, missing_information=missing,
            sources_used=sorted({c.evidence[0].source_id for c in claims}))
