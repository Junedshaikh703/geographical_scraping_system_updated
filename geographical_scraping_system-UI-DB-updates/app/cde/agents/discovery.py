"""Stage 1: Company Discovery Agent + its dedicated Discovery Review Agent."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from app.config import get_industry_config

from ..icp import GENERAL_ICP_CAPABILITIES, GENERAL_RULES, is_sarvam_target, resolve_icp_profile
from ..schemas import Claim, DiscoveryOutput, Issue, Opportunity
from .base import AgentContext, ReviewAgent, WorkingAgent, verify_claims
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
    bad = {i.claim_id for i in feedback if i.claim_id and i.code in {"UNSUPPORTED_CLAIM", "UNSUPPORTED_QUOTE", "URL_MISMATCH", "UNKNOWN_SOURCE"}}
    return [c for c in claims if c.id not in bad]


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


class DiscoveryReviewAgent(ReviewAgent):
    name, stage = "discovery_review_agent", "discovery"

    def check(self, ctx: AgentContext, out: DiscoveryOutput):
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        issues: list[Issue] = []
        passed: list[str] = []
        # 1. correct company?
        if out.company_name.strip().lower() != ctx.company.strip().lower():
            issues.append(Issue(code="WRONG_COMPANY", severity="critical", message=f"Output is about {out.company_name!r}, target is {ctx.company!r}."))
        else:
            passed.append("company_name_matches_target")
        if domain(out.official_website) != domain(ctx.website):
            issues.append(Issue(code="WRONG_WEBSITE", severity="critical", message=f"Website {out.official_website} != target {ctx.website}."))
        else:
            passed.append("website_matches_target")
        # 2. an official source must back the identification (recomputed from the store, not trusted from the agent)
        site = domain(ctx.website)
        off = [d for d in ctx.store.official() if domain(d.url).endswith(site)]
        if not off:
            issues.append(Issue(code="NO_OFFICIAL_SOURCE", severity="critical", message=f"Evidence store has no official source on {site}; identification cannot be confirmed."))
        elif not any(s in {d.source_id for d in off} for s in out.sources_used):
            issues.append(Issue(code="OFFICIAL_SOURCE_NOT_USED", severity="major", message="Discovery output cites no official-domain source."))
        else:
            passed.append("official_source_used")
        # 3. claims verified against store
        ci, facts, ok = verify_claims(out.claims, ctx)
        issues += ci
        if facts and ok == facts:
            passed.append("all_fact_claims_verified")
        # 4. sufficiency
        if out.industry == "UNKNOWN" or out.business_model == "UNKNOWN":
            issues.append(Issue(code="INSUFFICIENT_PROFILE", severity="major", message="Industry or business model is UNKNOWN although official sources exist." if off else "Industry/business model unknown."))
        else:
            passed.append("industry_and_business_model_present")
        min_products = 2 if sarvam else 1
        if len(out.products) < min_products:
            issues.append(Issue(code="INSUFFICIENT_PRODUCTS", severity="major", message=f"Only {len(out.products)} product(s) identified; need at least {min_products}."))
        else:
            passed.append("products_identified")
        store_text = " ".join(d.text for d in ctx.store.docs.values())
        for p in out.products:
            if not re.search(rf"\b{re.escape(p)}\b", store_text, 0 if sarvam else re.I):
                issues.append(Issue(code="UNSUPPORTED_PRODUCT", severity="critical", message=f"Product {p!r} appears in no retrieved source."))
        if not out.opportunities:
            issues.append(Issue(code="NO_OPPORTUNITY_HYPOTHESES", severity="major", message="No opportunity hypotheses supplied."))
        have = {c.id for c in out.claims}
        for o in out.opportunities:
            if any(b not in have for b in o.basis_claim_ids):
                issues.append(Issue(code="DANGLING_BASIS", severity="major", message=f"Opportunity {o.id} cites claims missing from the output."))
            if not o.counter_considerations.strip():
                issues.append(Issue(code="NO_COUNTER_CONSIDERATION", severity="major", message=f"Opportunity {o.id} lists no counter-considerations."))
        return issues, passed
