"""Deterministic detectors shared by working and review agents: contradictions, staleness, corroboration."""
from __future__ import annotations

import re
from collections import defaultdict

from .evidence import EvidenceStore
from .schemas import Conflict, ConflictValue

_NAME = r"(?:Dr\.\s)?([A-Z][a-z]+(?:\s[A-Z][a-z]+)+)"
_ROLES = r"(CEO|CTO|COO|CFO)"
_ROLE_PATTERNS = [
    re.compile(_NAME + r"\s\(" + _ROLES + r"\)"),             # "Dr. Vivek Raghavan (CEO)"
    re.compile(_NAME + r",\s" + _ROLES + r"\b"),               # "Pratyush Kumar, CEO, leads"
    re.compile(_NAME + r"\s(?:is|as)\s(?:the\s)?" + _ROLES),   # "X is the CEO"
]


def role_assertions(store: EvidenceStore) -> list[tuple[str, str, str, str]]:
    """(name, role, source_id, line) for every C-level assertion found in the corpus."""
    out = []
    for d in store.docs.values():
        for line in d.lines:
            for pat in _ROLE_PATTERNS:
                for m in pat.finditer(line):
                    out.append((m.group(1), m.group(2), d.source_id, line))
    return out


def detect_role_conflicts(store: EvidenceStore) -> list[Conflict]:
    by_role: dict[str, dict[str, list[tuple[str, str]]]] = defaultdict(lambda: defaultdict(list))
    for name, role, sid, line in role_assertions(store):
        by_role[role][name].append((sid, line))
    conflicts: list[Conflict] = []
    for role, names in by_role.items():
        if len(names) > 1:
            values = []
            for name, hits in names.items():
                sid, line = hits[0]
                values.append(ConflictValue(value=f"{name} is {role}", source_id=sid, url=store.docs[sid].url, quote=line))
            conflicts.append(Conflict(
                attribute=f"{role} identity", kind="CONTRADICTION", values=values,
                note=f"Sources assign the {role} title to different people. Not resolved automatically; BDA should confirm before addressing outreach."))
    return conflicts


_AMT = re.compile(r"\$\s?(\d[\d,.]*)\s?(M|Mn|million|B|Bn|billion)\b", re.I)
# the amount that was actually RAISED (not a planned or target round size)
_RAISED = re.compile(r"(?:\bhas raised|\braised|\braising|\bclosed)\s+(?:USD\s+)?\$?\s?(\d[\d,.]*)\s?(M|Mn|million|B|Bn|billion)\b", re.I)


def _to_millions(num: str, unit: str) -> float:
    v = float(num.replace(",", ""))
    return v * 1000 if unit.lower() in ("b", "bn", "billion") else v


def detect_funding_staleness(store: EvidenceStore) -> list[Conflict]:
    """Official page states a total raised that is smaller than a later round reported elsewhere."""
    stale_lines, later_lines = [], []
    for d in store.docs.values():
        for line in d.lines:
            m = _RAISED.search(line)
            if not m:
                continue
            amt = _to_millions(m.group(1), m.group(2))
            if re.search(r"\bhas raised\b", line, re.I) and "series" not in line.lower() and d.source_type == "OFFICIAL":
                stale_lines.append((d, line, amt))
            elif re.search(r"series b", line, re.I) and re.search(r"rais", line, re.I):
                later_lines.append((d, line, amt))
    out = []
    for d1, l1, a1 in stale_lines:
        later = [x for x in later_lines if x[2] > a1]
        if later:
            d2, l2, a2 = later[0]
            out.append(Conflict(
                attribute="total funding raised", kind="POSSIBLY_OUTDATED",
                values=[ConflictValue(value=f"${a1:g}M", source_id=d1.source_id, url=d1.url, quote=l1),
                        ConflictValue(value=f"${a2:g}M (Series B first close)", source_id=d2.source_id, url=d2.url, quote=l2)],
                note=f"The official extract states ${a1:g}M raised and carries no date; {len({x[0].source_id for x in later})} press source(s) report a later, larger round. The ${a1:g}M figure is likely the earlier round."))
    return out


def all_conflicts(store: EvidenceStore) -> list[Conflict]:
    return detect_role_conflicts(store) + detect_funding_staleness(store)


_STOP = set("the a an and or of to in on for with by is are was were has have its it as at from that this their be will can also more than into over under".split())


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9$]+", s.lower()) if t not in _STOP and len(t) > 2}


def corroborating_sources(store: EvidenceStore, source_id: str, quote: str, threshold: float = 0.5) -> list[str]:
    """Other documents containing a line that overlaps >= threshold of this quote's content tokens, anchored on shared numbers/names."""
    qt = _tokens(quote)
    if not qt:
        return []
    anchors = {t for t in qt if any(c.isdigit() for c in t) or t[0].isalpha() and len(t) > 4}
    found = []
    for d in store.docs.values():
        if d.source_id == source_id:
            continue
        for line in d.lines:
            lt = _tokens(line)
            if len(qt & lt) / len(qt) >= threshold and (anchors & lt):
                found.append(d.source_id)
                break
    return found


# Critical facts the verification stage must always assess. Any one pattern matching a line in a doc counts as support from that doc.
CRITICAL_FACTS: dict[str, list[str]] = {
    "company is headquartered in Bengaluru": [r"Bengaluru"],
    "founded in August 2023": [r"August 2023"],
    "Series B first close of $234M": [r"\$?234\s?(?:million|Mn|M)\b"],
    "Series B valuation $1.5B": [r"\$1\.5\s?(?:billion|Bn|B)\b"],
    "HCLTech is an investor/partner": [r"HCLTech"],
    "Tata Capital is a customer": [r"Tata Capital"],
    "SBI Life is a customer": [r"SBI Life"],
    "CRED / IDFC / LIC are customers": [r"\bCRED\b", r"\bIDFC\b", r"\bLIC\b"],
    "Sashikumar Sreedharan is President & CBO": [r"Sashikumar Sreedharan"],
    "serves 100+ enterprises and government institutions": [r"over 100 enterprises"],
    "company is hiring forward-deployed engineers": [r"forward-deployed engineers|FDEs?\b"],
    "SOC 2 Type II certification": [r"SOC 2"],
}


def critical_fact_sources(store: EvidenceStore, key: str) -> list[str]:
    pats = [re.compile(p, re.I) for p in CRITICAL_FACTS[key]]
    hits = []
    for d in store.docs.values():
        if any(p.search(l) for p in pats for l in d.lines):
            hits.append(d.source_id)
    return hits


def general_critical_patterns(company: str, city: str = "") -> dict[str, list[str]]:
    """Build dynamic critical verification patterns for any Dakini-scraped B2B company."""
    city_pat = re.escape(city.strip()) if city and city.strip() else r"(?:India|Mumbai|Bengaluru|Delhi|Bhubaneswar|Hyderabad|Pune|Chennai|Kolkata)"
    comp_tokens = [re.escape(w) for w in re.findall(r"[A-Za-z0-9]{3,}", company or "")[:2]]
    comp_pat = r"|".join(comp_tokens) if comp_tokens else r"company|agency|solutions"
    return {
        "official website retrieved": [r".+"],
        "company identity evidenced on official site": [comp_pat],
        "geographic location evidenced": [city_pat],
        "verified business contact channel": [r"(?:\+91|@|mailto:|tel:|phone|whatsapp|contact)"],
        "products or services evidenced": [r"\b(?:services?|solutions?|products?|marketing|seo|software|consulting|agency|platform)\b"],
        "leadership or decision-maker evidenced": [r"\b(?:founder|co-founder|ceo|cto|coo|cfo|managing director|director|principal|owner|partner)\b"],
    }


def general_critical_fact_sources(store: EvidenceStore, key: str, company: str, city: str = "") -> list[str]:
    patterns = general_critical_patterns(company, city)
    pats = [re.compile(p, re.I) for p in patterns[key]]
    if key == "official website retrieved":
        return sorted(d.source_id for d in store.official())
    hits = []
    for d in store.docs.values():
        if key == "company identity evidenced on official site" and d.source_type != "OFFICIAL":
            continue
        if any(p.search(l) for p in pats for l in d.lines):
            hits.append(d.source_id)
    return hits

