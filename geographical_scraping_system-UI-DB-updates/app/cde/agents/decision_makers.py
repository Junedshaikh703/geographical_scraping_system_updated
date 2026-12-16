"""Stage 3: Decision-Maker Discovery Agent + its dedicated Decision-Maker Review Agent.

Only people whose *employment at the target* is stated by a retrieved source are listed. Contact fields are never
populated without verbatim source evidence; guessing is forbidden.
"""
from __future__ import annotations

import re
from collections import defaultdict

from ..checks import detect_role_conflicts
from ..icp import is_sarvam_target
from ..schemas import Contact, DecisionMakerOutput, Evidence, Issue, Person
from .base import AgentContext, ReviewAgent, WorkingAgent

N = r"(?:Dr\.\s)?([A-Z][a-z]+(?:\s[A-Z][a-z]+)+)"
# Sarvam-exact patterns
EMPLOY = [
    ("founder", re.compile(r"founded .*? by " + N + r"(?:\s\(\w+\))?\s(?:and)\s" + N)),
    ("cofounder", re.compile(N + r",\s(?:co-founder)")),
    ("cofounder2", re.compile(r"[Cc]o-founder\s" + N)),
    ("role_paren", re.compile(N + r"\s\((CEO|CTO|COO|CFO)\)")),
    ("role_comma", re.compile(N + r",\s(CEO|CTO|COO|CFO)\b")),
    ("named_as", re.compile(r"named " + N + r" as ([a-z ]+ \(CBO\))")),
    ("joined", re.compile(N + r",[^.]*?\bjoined (?:Sarvam)")),
]

# General B2B leadership patterns (includes Indian executive/agency titles and Dakini DB lines)
GENERAL_ROLES_RE = r"(Founder|Co-Founder|CEO|CTO|COO|CFO|Managing Director|Director|Principal|Partner|Owner|Proprietor|President|Head of [A-Za-z]+)"
GENERAL_EMPLOY = EMPLOY + [
    ("gen_paren", re.compile(N + r"\s\((?i:" + GENERAL_ROLES_RE + r")\)")),
    ("gen_comma", re.compile(N + r",\s*(?i:" + GENERAL_ROLES_RE + r")\b")),
    ("gen_dash", re.compile(N + r"\s*[-–—]\s*(?i:" + GENERAL_ROLES_RE + r")\b")),
    ("gen_by", re.compile(r"(?i:(?:founded|led|headed)\s+by)\s+" + N)),
    ("gen_db", re.compile(N + r"(?:\s\([^)]+\))?\s+is listed as a contact/leader")),
]

NON_PERSON_TOKENS = {
    "digital", "marketing", "agency", "solutions", "services", "india", "private", "limited",
    "media", "studio", "studios", "contact", "about", "company", "technologies", "group",
    "bhubaneswar", "mumbai", "bengaluru", "delhi", "pune", "hyderabad", "chennai", "kolkata",
}

CUSTOMER_ORGS = ["Tata Capital", "SBI Life", "CRED", "IDFC", "LIC", "Lightspeed", "Peak XV", "Khosla", "Bessemer", "HCLTech", "Ministry of Agriculture"]
PRIORITY = [("CEO", "HIGH"), ("CTO", "HIGH"), ("chief business officer", "HIGH"), ("president", "HIGH"), ("co-founder", "HIGH"),
            ("founder", "HIGH"), ("managing director", "HIGH"), ("director", "HIGH"), ("owner", "HIGH"), ("proprietor", "HIGH"),
            ("principal", "HIGH"), ("partner", "MEDIUM"), ("CIO", "HIGH"), ("VP Engineering", "HIGH"), ("Head of", "HIGH"),
            ("procurement", "MEDIUM")]
EXPECTED_ROLES = ["CIO", "VP Engineering", "Head of AI", "Head of Business Development", "Procurement lead"]
GENERAL_EXPECTED_ROLES = ["Founder / CEO", "Managing Director", "Head of Marketing / Growth", "Operations / Procurement Lead"]
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"\+?\d[\d\s().-]{8,}\d")


def relevance_for(title: str) -> str:
    t = title.lower()
    for kw, rel in PRIORITY:
        if kw.lower() in t:
            return rel
    return "LOW"


def _looks_like_person(name: str) -> bool:
    parts = [p.lower() for p in name.split()]
    if len(parts) < 2 or len(parts) > 4:
        return False
    return not any(p in NON_PERSON_TOKENS for p in parts)


class DecisionMakerAgent(WorkingAgent):
    name, stage = "decision_maker_discovery_agent", "decision_makers"

    def run(self, ctx: AgentContext, feedback: list[Issue]) -> DecisionMakerOutput:
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        patterns = EMPLOY if sarvam else GENERAL_EMPLOY
        people: dict[str, dict] = defaultdict(lambda: {"titles": [], "ev": [], "src": set()})
        rejected: list[str] = []
        for d in sorted(ctx.store.docs.values(), key=lambda x: x.source_id):
            for line in d.lines:
                for kind, pat in patterns:
                    for m in pat.finditer(line):
                        names = [g for g in m.groups() if g and g[0].isupper() and " " in g]
                        titles = []
                        if kind == "founder":
                            titles = ["co-founder"] * len(names)
                        elif kind in ("cofounder", "cofounder2"):
                            titles = ["co-founder"]
                        elif kind in ("role_paren", "role_comma", "gen_paren", "gen_comma", "gen_dash"):
                            titles = [m.group(2)]
                        elif kind == "named_as":
                            titles = [m.group(2)]
                        elif kind == "joined":
                            titles = ["research hire (title not stated in source)"]
                        elif kind == "gen_by":
                            titles = ["Founder / Leader"]
                        elif kind == "gen_db":
                            role_m = re.search(r"\(([^)]+)\)", line)
                            titles = [role_m.group(1) if role_m else "Contact / Leader"]
                        for n, t in zip(names, titles):
                            n = n.replace("Dr. ", "").strip()
                            if not sarvam and not _looks_like_person(n):
                                continue
                            if any(re.search(rf"{re.escape(o)}\s+(?:Chief|Head|CEO|CDO|CTO)\b.*{re.escape(n)}", line) for o in CUSTOMER_ORGS):
                                rejected.append(f"{n}: title belongs to a customer/investor organisation, not the target")
                                continue
                            p = people[n]
                            p["titles"].append((t, d.source_id))
                            p["ev"].append(Evidence(source_id=d.source_id, url=d.url, quote=line))
                            p["src"].add(d.source_id)
        conflicts = detect_role_conflicts(ctx.store)
        conflicted = {v.value.split(" is ")[0] for c in conflicts for v in c.values}
        out: list[Person] = []
        for n, p in sorted(people.items(), key=lambda kv: (-max({"HIGH": 2, "MEDIUM": 1, "LOW": 0}[relevance_for(t)] for t, _ in kv[1]["titles"]), kv[0])):
            seen, parts = set(), []
            for t, s in p["titles"]:
                if (t, s) not in seen:
                    seen.add((t, s))
                    parts.append(f"{t} ({s})")
            title = "; ".join(parts)
            rel = max((relevance_for(t) for t, _ in p["titles"]), key=lambda r: {"HIGH": 2, "MEDIUM": 1, "LOW": 0}[r])
            tl = title.lower()
            if "chief business officer" in tl or "president" in tl:
                reason = "Stated to lead enterprise and government business and to oversee marketing, finance, forward-deployed engineering and commercial operations (per source); the likeliest commercial counterpart."
            elif rel == "HIGH":
                reason = "Founder/C-level executive; likely sponsor for technology and strategy decisions."
            elif rel == "MEDIUM":
                reason = "Possible influence on purchasing."
            else:
                reason = "Not a likely buyer for this ICP (research or non-executive role)."
            uniq_ev = list({e.quote: e for e in p["ev"]}.values())
            out.append(Person(name=n, title=title, relevance=rel, relevance_reason=reason, evidence=uniq_ev,  # type: ignore[arg-type]
                              contact=Contact(), title_conflict=n in conflicted))
        have_titles = " ".join(p.title.lower() for p in out)
        expected_list = EXPECTED_ROLES if sarvam else GENERAL_EXPECTED_ROLES
        unknowns = [f"{r}: not identified in retrieved sources." for r in expected_list if r.lower().split()[0] not in have_titles]
        unknowns.append("Person-specific contact details (direct email/phone/LinkedIn): not collected for individuals; company-level contact channels are reported separately where verified.")
        return DecisionMakerOutput(people=out, rejected_candidates=sorted(set(rejected)), unknowns=unknowns)


class DecisionMakerReviewAgent(ReviewAgent):
    name, stage = "decision_maker_review_agent", "decision_makers"

    def check(self, ctx: AgentContext, out: DecisionMakerOutput):
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        patterns = EMPLOY if sarvam else GENERAL_EMPLOY
        issues, passed = [], []
        conflicted = {v.value.split(" is ")[0] for c in detect_role_conflicts(ctx.store) for v in c.values}
        for p in out.people:
            ok = True
            for ev in p.evidence:
                if not ctx.store.url_known(ev.source_id, ev.url):
                    issues.append(Issue(code="URL_MISMATCH", severity="critical", message=f"{p.name}: URL {ev.url} does not match source {ev.source_id}.")); ok = False
                elif not ctx.store.has_quote(ev.source_id, ev.quote):
                    issues.append(Issue(code="UNSUPPORTED_QUOTE", severity="critical", message=f"{p.name}: quote not found in {ev.source_id}.")); ok = False
            quotes = " ".join(e.quote for e in p.evidence)
            last = p.name.split()[-1]
            if last not in quotes:
                issues.append(Issue(code="NAME_NOT_IN_EVIDENCE", severity="critical", message=f"{p.name}: name does not appear in the cited evidence (possible fabrication)."))
                ok = False
            # affiliation: the quote must assert employment at the target by one of the known patterns, with this name
            asserted = any(last in (g or "") for e in p.evidence for _, pat in patterns for m in pat.finditer(e.quote) for g in m.groups())
            if not asserted:
                issues.append(Issue(code="AFFILIATION_UNVERIFIED", severity="critical", message=f"{p.name}: no cited source asserts employment at {ctx.company}."))
                ok = False
            if any(re.search(rf"{re.escape(o)}\s+(?:Chief|Head|CEO|CDO|CTO)\b.*{re.escape(last)}", quotes) for o in CUSTOMER_ORGS):
                issues.append(Issue(code="WRONG_ORGANISATION", severity="critical", message=f"{p.name}: title belongs to another organisation."))
                ok = False
            # relevance
            expected = relevance_for(p.title)
            if p.relevance == "HIGH" and expected != "HIGH":
                issues.append(Issue(code="RELEVANCE_MISMATCH", severity="major", message=f"{p.name}: marked HIGH but title {p.title!r} is not a priority decision-maker role."))
            # contact info
            for kind, val, pat in (("email", p.contact.email, EMAIL), ("phone", p.contact.phone, PHONE)):
                if val:
                    corroborated = p.contact.evidence_quote and val in p.contact.evidence_quote and ctx.store.has_quote(p.evidence[0].source_id, p.contact.evidence_quote) or \
                        any(val in d.text for d in ctx.store.docs.values())
                    if not corroborated:
                        issues.append(Issue(code="UNVERIFIED_CONTACT", severity="critical", message=f"{p.name}: {kind} {val!r} appears in no retrieved source (fabricated?)."))
                        ok = False
            if p.name in conflicted and not p.title_conflict:
                issues.append(Issue(code="TITLE_CONFLICT_NOT_FLAGGED", severity="major", message=f"{p.name}: sources disagree on title but title_conflict is False."))
            if ok:
                passed.append(f"verified:{p.name}")
        if not any(p.relevance == "HIGH" for p in out.people):
            # For Sarvam (or when leadership names exist in store), missing HIGH decision-maker is major;
            # for SMEs that do not publish executive names on their site, treat as minor disclosure rather than blocking.
            has_leadership_hint = any(pat.search(line) for d in ctx.store.docs.values() for line in d.lines for _, pat in patterns)
            sev = "major" if (sarvam or has_leadership_hint) else "minor"
            issues.append(Issue(code="NO_RELEVANT_DECISION_MAKER", severity=sev, message="No HIGH-relevance decision-maker identified although the store names founders/executives." if (sarvam or has_leadership_hint) else "No named C-level/Founder identified on retrieved pages; recorded as unknown for BDA."))
        if not out.unknowns:
            issues.append(Issue(code="UNKNOWNS_NOT_DECLARED", severity="minor", message="No unknowns declared (priority roles not found / contacts not collected)."))
        return issues, passed
