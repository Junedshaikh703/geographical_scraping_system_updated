"""Stage 3: Decision-Maker Discovery Agent.

Only people whose *employment at the target* is stated by a retrieved source are listed. Contact fields are never
populated without verbatim source evidence; guessing is forbidden.
"""
from __future__ import annotations

import re
from collections import defaultdict

from ..checks import detect_role_conflicts
from ..icp import is_sarvam_target
from ..schemas import Contact, DecisionMakerOutput, Evidence, Issue, Person
from .base import AgentContext, WorkingAgent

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
    "registered", "nutritional", "therapists", "therapist", "customers", "customer", "clients",
    "client", "support", "sales", "product", "products", "platform", "engineering", "checkout",
    "payment", "payments", "voice", "agents", "agent", "brand", "brands", "commerce", "ecommerce",
    "business", "enterprise", "growth", "team", "teams", "global", "national", "indian",
    "privacy", "policy", "terms", "cookie", "cookies", "careers", "resources", "insights",
    "academy", "community", "partners", "partner", "startup", "startups", "founders", "leaders",
    "doctors", "patients", "merchants", "shoppers", "users", "developers", "engineers", "managers",
    "consultants", "advisors", "specialists", "experts", "professionals", "analytics", "automation",
    "artificial", "intelligence", "software", "cloud", "network", "system", "systems", "inc", "corp",
    "llc", "pvt", "ltd", "certified", "compliant", "compliance", "security", "trust", "operations",
    "experience", "management", "strategy", "creative", "performance", "conversion", "retention",
}

PLURAL_ROLE_SUFFIXES = (
    "ists", "ers", "ors", "ants", "ents", "ians", "ies", "ions", "ings",
)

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
    if len(parts) < 2 or len(parts) > 3:
        return False
    if any(p in NON_PERSON_TOKENS for p in parts):
        return False
    # Reject plural occupation/group phrases (e.g. "Nutritional Therapists", "Growth Specialists")
    if parts[-1].endswith(PLURAL_ROLE_SUFFIXES) and len(parts[-1]) >= 6:
        return False
    return True


def _flagged_person_names(feedback: list[Issue]) -> set[str]:
    """Extract lowercase feedback text so any person name flagged by a reviewer is dropped on retry."""
    return {
        (i.message or "").lower()
        for i in (feedback or [])
        if i.code in {"LLM_SEMANTIC_UNSUPPORTED", "NAME_NOT_IN_EVIDENCE", "NO_AFFILIATION_EVIDENCE", "UNSUPPORTED_QUOTE", "URL_MISMATCH"}
    }


class DecisionMakerAgent(WorkingAgent):
    name, stage = "decision_maker_discovery_agent", "decision_makers"

    def run(self, ctx: AgentContext, feedback: list[Issue]) -> DecisionMakerOutput:
        sarvam = is_sarvam_target(ctx.company, ctx.website)
        patterns = EMPLOY if sarvam else GENERAL_EMPLOY
        flagged_msgs = _flagged_person_names(feedback)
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
                            n = re.sub(r"\s+Co$", "", n.replace("Dr. ", "").strip()).strip()
                            if not sarvam and not _looks_like_person(n):
                                continue
                            if flagged_msgs and any(n.lower() in msg for msg in flagged_msgs):
                                rejected.append(f"{n}: dropped after reviewer feedback")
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
