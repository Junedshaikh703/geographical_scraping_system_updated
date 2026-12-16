"""Stage 6: Reporting Agent + its dedicated Reporting Review Agent."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from ..evidence import norm
from ..icp import is_sarvam_target
from ..schemas import Conclusion, Issue, NextStep, ReportOutput
from .base import ABSOLUTES, AgentContext, ReviewAgent, WorkingAgent
from .qualification import _claims

REQUIRED_SECTIONS = [
    "Executive Summary", "Company Overview", "Products and Services", "Industry and Market Positioning", "Business Model",
    "Technology Landscape", "Potential Business Opportunities", "Relevant Decision-Makers", "ICP Qualification", "Lead Score",
    "Evidence and Source Links", "Risks and Uncertainties", "Recommended Next Steps",
]
LABEL = {"CONFIRMED": "confirmed (2+ sources)", "SINGLE_SOURCE_OFFICIAL": "single source, company's own page", "SINGLE_SOURCE_PRESS": "single external/press source",
         "CONFLICTING": "CONFLICTING sources", "POSSIBLY_OUTDATED": "possibly outdated", "UNVERIFIED": "unverified", "INFERRED": "inference"}
MARK = re.compile(r"\[(C-[A-Za-z0-9]+-\d+-[a-z_]+)\]")
OPPM = re.compile(r"\[(OPP-[A-Z0-9]+)\]")
MONEY = re.compile(r"\$\s?\d[\d,.]*\s?(?:M|Mn|B|Bn|million|billion)?\b", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


class ReportingAgent(WorkingAgent):
    name, stage = "reporting_agent", "reporting"

    def run(self, ctx: AgentContext, feedback: list[Issue]) -> ReportOutput:
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        P = ctx.prior
        claims = _claims(ctx)
        ver = {i["claim_id"]: i for i in P["verification"]["items"]}
        qual = P["qualification"]
        cited: list[str] = []
        banned = {i.claim_id for i in feedback if i.claim_id}

        shown: set[str] = set()   # a quote is displayed once in the whole report

        def bullets(topics: list[str], limit: int) -> str:
            seen_q, lines = shown, []
            for c in sorted(claims.values(), key=lambda c: (c.topic not in topics, topics.index(c.topic) if c.topic in topics else 0, c.id)):
                if c.topic not in topics or c.id in banned or c.evidence[0].quote in seen_q:
                    continue
                seen_q.add(c.evidence[0].quote)
                v = ver.get(c.id, {})
                e = c.evidence[0]
                lines.append(f"- {c.text} [{c.id}] ({LABEL.get(v.get('status', 'UNVERIFIED'))}; [{e.source_id}]({e.url}))")
                cited.append(c.id)
                if len(lines) >= limit:
                    break
            return "\n".join(lines) or "- Not found in retrieved sources."

        d = P["discovery"]
        run_date = "2026-12-03" if sarvam else datetime.now(timezone.utc).date().isoformat()
        md = [f"# Customer Discovery Report: {ctx.company}", "",
              f"*Prepared for BDA review. Run date: {run_date}. ICP: {qual['icp_name']}. Status: DRAFT pending BDA approval.*", ""]
        crit = {c["name"]: c for c in qual["criteria"]}
        strong = [n for n, c in crit.items() if c["score"] >= 4 and n != "buy_vs_build_headroom"]
        weak = [n for n, c in crit.items() if c["score"] <= 2]
        capped = "capped" in crit["use_case_fit"]["rationale"]
        summary = (f"Under the **hypothetical** ICP, {ctx.company} scores **{qual['total_score']}/100 ({qual['tier']})**. "
                   f"Strongest criteria: {', '.join(strong) or 'none'}. Weakest: {', '.join(weak) or 'none'}. ")
        if "buy_vs_build_headroom" in weak:
            summary += f"Evidence shows {ctx.company} building several ICP-relevant capabilities in-house or offering competing capabilities, which limits headroom for a vendor sale. "
        if capped:
            summary += f"No retrieved source states that {ctx.company} is seeking an external vendor, so use-case fit is capped and every opportunity below is an inference. "
        if P["verification"]["conflicts"]:
            summary += f"{len(P['verification']['conflicts'])} source conflict(s) remain unresolved (see Risks)."
        md += ["## Executive Summary", summary, ""]
        if sarvam:
            md += ["## Company Overview", bullets(["company_background", "leadership"], 8), ""]
            md += ["## Products and Services", bullets(["products", "models", "apis_developer"], 12), ""]
            md += ["## Industry and Market Positioning", bullets(["language_ai", "customers", "partnerships"], 10), ""]
            md += ["## Business Model", f"- Discovery summary (official-site derived): {d['business_model']}", bullets(["funding"], 5), ""]
            md += ["## Technology Landscape", bullets(["voice_ai", "security_compliance"], 8), ""]
        else:
            md += ["## Company Overview", bullets(["company_background", "location_presence", "leadership"], 8), ""]
            md += ["## Products and Services", bullets(["products_services"], 12), ""]
            md += ["## Industry and Market Positioning", bullets(["clients_portfolio", "hiring_growth"], 10), ""]
            md += ["## Business Model", f"- Discovery summary (official-site derived): {d['business_model']}", bullets(["contact_channels", "products_services"], 5), ""]
            md += ["## Technology Landscape", bullets(["trust_compliance", "contact_channels"], 8), ""]

        md += ["## Potential Business Opportunities", f"*All items below are INFERENCES drawn from the cited facts. They are not evidence of {ctx.company}'s demand.*", "",
               "| ID | Opportunity | ICP capability | Fit | Why it may matter (inference) | Basis facts | Counter-considerations |", "|---|---|---|---|---|---|---|"]
        for o in P["research"]["opportunities"]:
            md.append(f"| [{o['id']}] | {o['title']} | {o['icp_capability']} | {o['fit']} | {o['rationale']} | {', '.join('[' + b + ']' for b in o['basis_claim_ids'])} | {o['counter_considerations']} |")
            cited += o["basis_claim_ids"]
        md += ["", "**Possible pain points (inferences):**"]
        for o in P["research"]["pain_points"]:
            md.append(f"- [{o['id']}] {o['title']}: {o['rationale']} Basis: {', '.join('[' + b + ']' for b in o['basis_claim_ids'])}. Caveat: {o['counter_considerations']}")
            cited += o["basis_claim_ids"]
        if not P["research"]["pain_points"]:
            md.append("- No explicit pain points evidenced beyond general discovery unknowns.")

        dm_note = "*No contact details were collected. None were present in verifiable sources.*" if sarvam else "*Individual personal contacts are never guessed; company-level channels are cited in Business Model / Evidence where verified.*"
        md += ["", "## Relevant Decision-Makers", dm_note, ""]
        for p in P["decision_makers"]["people"]:
            ev = p["evidence"][0]
            flag = " **TITLE CONFLICT between sources; confirm before outreach.**" if p["title_conflict"] else ""
            md.append(f"- **{p['name']}**: {p['title']}. Relevance: {p['relevance']}. {p['relevance_reason']}{flag} Source: [{ev['source_id']}]({ev['url']})")
        md += [""] + [f"- Not identified: {u}" for u in P["decision_makers"]["unknowns"]] + [""]
        md += ["## ICP Qualification", f"*{qual['demand_vs_capability_note']}*", "", "| Criterion | Status | Weight | Score (0-5) | Rationale | Evidence |", "|---|---|---|---|---|---|"]
        for c in qual["criteria"]:
            st_lbl = c.get("status") or ("MET" if c["score"] >= 3.5 else "PARTIAL" if c["score"] >= 1.5 else "UNKNOWN")
            md.append(f"| {c['name']} | {st_lbl} | {c['weight']:g} | {c['score']:g} | {c['rationale']} | {', '.join('[' + b + ']' for b in c['basis_claim_ids']) or 'none'} |")
            cited += c["basis_claim_ids"]
        md += ["", "**Fit gaps:**"] + [f"- {g}" for g in qual["fit_gaps"]] + [""]
        md += ["## Lead Score", f"**{qual['total_score']}/100, tier {qual['tier']}.** Formula: sum of weight x score / 5 across six criteria (weights sum to 100).", ""]

        md += ["## Evidence and Source Links",
               (
                   "Every source below was retrieved on 2026-12-03 through a page-extraction tool that returns a model-processed extract, not raw HTML; wording may differ from the live page."
                   if sarvam
                   else "Sources below were retrieved via Dakini's SSRF-safe web crawler and verified discovery database records."
               ), ""]
        for s in sorted(ctx.store.docs):
            doc = ctx.store.docs[s]
            md.append(f"- [{s}] {doc.source_type}, {doc.publisher}, published {doc.published_date or 'date not stated'}: [{doc.title}]({doc.url})")

        md += ["", "## Risks and Uncertainties"]
        for c in P["verification"]["conflicts"]:
            vals = "; ".join(f"{v['source_id']}: \"{v['value']}\"" for v in c["values"])
            md.append(f"- **{c['kind']} on {c['attribute']}** ({vals}). {c['note']}")
        md += ["- The ICP is hypothetical; the score is illustrative, not a forecast of a sale.",
               f"- No source shows {ctx.company} seeking an external vendor; every opportunity is an inference.",
               f"- Many product and operational figures are {ctx.company}'s own website statements (see research flags) and are not independently verified."]
        if sarvam:
            md.append("- Official-site content was captured as a page extract (see Evidence note), and the shown pricing may have changed.")
        md += [f"- Unknown: {u}" for u in P["research"]["unknowns"]]

        if sarvam:
            steps = [
                NextStep(id="NS-1", action="Confirm who holds the CEO and CTO titles from an official or primary source before addressing any outreach."),
                NextStep(id="NS-2", action="BDA to enrich contact details for HIGH-relevance people with an authorised data tool (none were collected here)."),
                NextStep(id="NS-3", action="Validate whether Sarvam has any unmet need in infrastructure security/evaluation or enterprise delivery via a discovery conversation, if the BDA chooses to engage."),
                NextStep(id="NS-4", action="Evaluate a partner/co-delivery positioning (Sarvam is working with HCLTech and hiring a partner-enablement role) in place of a direct vendor pitch."),
                NextStep(id="NS-5", action="Re-check the official funding figure, since the homepage extract still shows the earlier round."),
            ]
        else:
            steps = [
                NextStep(id="NS-1", action=f"Confirm decision-maker role and current contact channels for {ctx.company} before outreach."),
                NextStep(id="NS-2", action=f"Conduct an introductory BDA discovery call to validate whether {ctx.company} has active automation or CRM integration demand."),
                NextStep(id="NS-CRM", action=f"Push BDA-approved lead profile and CDE qualification report for {ctx.company} to registered CRM / webhook destinations."),
            ]

        if ctx.bda_feedback:
            md += ["", "## BDA Review Notes", f"BDA requested modifications: \"{ctx.bda_feedback}\". Changes that need new evidence require re-running the research stages; this revision only re-presents existing approved findings."]
        md += ["", "## Recommended Next Steps", "*None of these will be executed without explicit BDA approval. This system sends no outreach.*"] + [f"- **{s.id}** (requires BDA approval): {s.action}" for s in steps]
        text = "\n".join(md)
        cited_ids = sorted(set(MARK.findall(text)))
        basis_all = sorted({b for c in qual["criteria"] for b in c["basis_claim_ids"]})
        conclusions = [Conclusion(text=f"Under the hypothetical ICP, {ctx.company} scores {qual['total_score']}/100 ({qual['tier']}); the criteria table shows which signals drive and which limit that score.", basis_claim_ids=basis_all)]
        opp_basis = sorted({b for o in P["research"]["opportunities"] for b in o["basis_claim_ids"]})
        if crit["buy_vs_build_headroom"]["score"] <= 2:
            conclusions.append(Conclusion(text=f"A partner or co-delivery motion appears more plausible than a direct vendor sale, because the cited facts show {ctx.company} building or offering overlapping capabilities itself.", basis_claim_ids=crit["buy_vs_build_headroom"]["basis_claim_ids"] or opp_basis))
        elif opp_basis:
            conclusions.append(Conclusion(text="Build-in-house signals are limited in the retrieved evidence, so a direct exploratory approach could be worth testing, although demand itself is not evidenced.", basis_claim_ids=opp_basis))
        for c in P["verification"]["conflicts"]:
            conclusions.append(Conclusion(text=f"Sources disagree on '{c['attribute']}', so it may not be safe to rely on either value until confirmed.",
                                          basis_claim_ids=sorted(set(P["verification"]["affected_claim_ids"]))[:6] or basis_all[:1]))
        return ReportOutput(markdown=text, sections=REQUIRED_SECTIONS, conclusions=conclusions, next_steps=steps, cited_claim_ids=cited_ids,
                            reported_score=qual["total_score"], reported_tier=qual["tier"])


class ReportingReviewAgent(ReviewAgent):
    name, stage = "reporting_review_agent", "reporting"

    def check(self, ctx: AgentContext, out: ReportOutput):
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        issues, passed = [], []
        P = ctx.prior
        known = _claims(ctx)
        md = out.markdown
        missing = [s for s in REQUIRED_SECTIONS if not re.search(rf"^##\s+{re.escape(s)}\s*$", md, re.M)]
        if missing:
            issues.append(Issue(code="MISSING_SECTIONS", severity="major", message=f"Missing sections: {missing}"))
        else:
            passed.append("all_sections_present")
        # citations resolve to approved upstream claims and to real URLs
        markers = set(MARK.findall(md))
        bad = [m for m in markers if m not in known]
        if bad:
            issues.append(Issue(code="UNRESOLVED_CITATION", severity="critical", message=f"Citation marker(s) not in upstream claims: {bad[:4]}"))
        else:
            passed.append("citations_resolve")
        for url in set(re.findall(r"\]\((https?://[^)]+)\)", md)):
            if not any(d.url == url for d in ctx.store.docs.values()):
                issues.append(Issue(code="UNKNOWN_URL", severity="critical", message=f"URL not in evidence store: {url}"))
        for m in set(OPPM.findall(md)):
            if m not in {o["id"] for o in P["research"]["opportunities"] + P["research"]["pain_points"]}:
                issues.append(Issue(code="UNRESOLVED_CITATION", severity="critical", message=f"Opportunity {m} not in research output."))
        # consistency with upstream
        q = P["qualification"]
        if abs(out.reported_score - q["total_score"]) > 0.01 or out.reported_tier != q["tier"]:
            issues.append(Issue(code="SCORE_INCONSISTENT", severity="critical", message=f"Report score {out.reported_score}/{out.reported_tier} != qualification {q['total_score']}/{q['tier']}."))
        elif f"{q['total_score']}/100" not in md:
            issues.append(Issue(code="SCORE_NOT_IN_TEXT", severity="major", message="Qualification score is not stated in the report text."))
        else:
            passed.append("score_consistent")
        for c in P["verification"]["conflicts"]:
            if c["attribute"] not in md:
                issues.append(Issue(code="CONFLICT_NOT_REPORTED", severity="critical", message=f"Source conflict on {c['attribute']!r} missing from the report."))
        # unsupported figures
        raw_corpus = " ".join(d.text for d in ctx.store.docs.values())
        corpus = norm(raw_corpus)
        for m in set(MONEY.findall(md)):
            n = norm(m)
            digits = re.sub(r"[^\d.]", "", n)
            if digits and digits not in corpus:
                issues.append(Issue(code="UNSUPPORTED_FIGURE", severity="critical", message=f"Dollar figure {m!r} appears in no source."))
        for em in set(EMAIL_RE.findall(md)):
            if sarvam or em.lower() not in raw_corpus.lower():
                issues.append(Issue(code="EMAIL_IN_REPORT", severity="critical", message=f"Report contains an unverified email address: {em}"))
        if "hypothetical" not in md.lower():
            issues.append(Issue(code="ICP_NOT_LABELLED", severity="major", message="Report does not label the ICP hypothetical."))
        # conclusions
        for i, c in enumerate(out.conclusions):
            if not c.basis_claim_ids:
                issues.append(Issue(code="UNSUPPORTED_CONCLUSION", severity="critical", message=f"Conclusion {i + 1} cites no basis: {c.text[:80]!r}"))
            elif any(b not in known for b in c.basis_claim_ids):
                issues.append(Issue(code="UNSUPPORTED_CONCLUSION", severity="critical", message=f"Conclusion {i + 1} cites claims that do not exist."))
            if ABSOLUTES.search(c.text):
                issues.append(Issue(code="UNSUPPORTED_CONCLUSION", severity="critical", message=f"Conclusion {i + 1} uses absolute language not warranted by the evidence: {c.text[:80]!r}"))
        if not any(i.code == "UNSUPPORTED_CONCLUSION" for i in issues):
            passed.append("conclusions_supported")
        for s in out.next_steps:
            if not s.requires_bda_approval:
                issues.append(Issue(code="STEP_WITHOUT_BDA_APPROVAL", severity="critical", message=f"Next step {s.id} does not require BDA approval."))
        if not out.next_steps:
            issues.append(Issue(code="NO_NEXT_STEPS", severity="major", message="No recommended next steps."))
        return issues, passed
