"""Deterministic evidence -> claim extraction shared by the discovery and research agents."""
from __future__ import annotations

import re

from ..evidence import EvidenceStore
from ..icp import GENERAL_RULES, RULES, SignalRule
from ..schemas import Claim, ClaimKind, Evidence, Opportunity

# topic -> regex over a source line. Order = priority for display only.
TOPICS: dict[str, str] = {
    "company_background": r"headquartered|legal entity|tagline|headline|\bfounded\b|aims to build|Indian company building|India-first|IndiaAI Mission",
    "leadership": r"founder|\bCEO\b|\bCTO\b|president and chief|chief business officer|co-founder",
    "products": r"Voice Agents|\bStudio\b|\bArya\b|Doc Agents|Content Studio|Token Factory|Document AI|Work Agents|Coding Agents|Sarvam Edge|Model Training|Prism",
    "models": r"Sarvam 105B|Sarvam 30B|Sarvam-M|Bulbul|Saaras|Sarvam Vision|Mayura|Sarvam Translate|new suite of Indian language AI models",
    "apis_developer": r"\bAPI\b|developer|Developer|documentation|free tier|dashboard",
    "voice_ai": r"[Vv]oice|[Ss]peech|Text-to-Speech|Bulbul|Saaras|telephony",
    "language_ai": r"Indian languages|multilingual|[Tt]ranslat|Indic|11 Indian languages|22 languages",
    "customers": r"Tata Capital|SBI Life|Ministry of Agriculture|\bCRED\b|IDFC|\bLIC\b|policyholders|farmers|customers include|over 100 enterprises",
    "partnerships": r"HCLTech|NVIDIA|Cognizant|partner",
    "funding": r"\braised\b|\braising\b|Series [AB]|\bvaluation\b|\binvestors?\b|\$\d",
    "hiring": r"hiring|open positions|FDEs?\b|forward-deployed|recruiting",
    "developments": r"Epoch|hire came|joined|named .* as|appointment|recent releases|launch|plans to|aims at|announced",
    "security_compliance": r"SOC 2|\bISO\b|DPDP|data residency|audit trails",
    "deployment_model": r"on-prem|forward-deployed|deployment flexibility|Sarvam Edge|On-Device",
}

REQUIRED_TOPICS = ["company_background", "leadership", "products", "models", "apis_developer", "voice_ai",
                   "language_ai", "customers", "partnerships", "funding", "hiring", "developments"]

GENERAL_TOPICS: dict[str, str] = {
    "company_background": r"\b(?:about|founded|established|since|mission|overview|agency|company|firm|studio|consultancy|operates in)\b",
    "location_presence": r"\b(?:headquarters|branch|office|address|pin|india|mumbai|bengaluru|bangalore|delhi|bhubaneswar|hyderabad|pune|chennai|kolkata|ahmedabad|jaipur|noida|gurugram|gurgaon)\b",
    "products_services": r"\b(?:services?|solutions?|offerings?|products?|marketing|seo|ppc|social media|branding|content|software|development|cloud|healthcare|real estate|consulting|platform|analytics|automation)\b",
    "contact_channels": r"(?:\+91|@|mailto:|tel:|whatsapp|phone|call us|get in touch|contact)",
    "leadership": r"\b(?:founder|co-founder|ceo|cto|coo|cfo|managing director|director|principal|partner|owner|proprietor|president|head of)\b",
    "clients_portfolio": r"\b(?:clients?|customers?|brands?|portfolio|case stud(?:y|ies)|testimonials?|trusted by|partners?)\b",
    "hiring_growth": r"\b(?:hiring|careers?|openings?|join our team|team of|employees|professionals|specialists|years)\b",
    "trust_compliance": r"\b(?:iso|soc 2|dpdp|gdpr|certified|google partner|meta partner|award|cin|gst|privacy)\b",
}

GENERAL_REQUIRED_TOPICS = [
    "company_background",
    "location_presence",
    "products_services",
    "contact_channels",
    "leadership",
    "clients_portfolio",
]


def build_pool(store: EvidenceStore, topics: dict[str, str] | None = None, ensure_nonempty: bool = False) -> list[Claim]:
    """Every (source line, topic) pair that matches becomes a FACT claim whose quote is the line itself."""
    topic_map = topics or TOPICS
    pool: list[Claim] = []
    for d in sorted(store.docs.values(), key=lambda x: x.source_id):
        for i, line in enumerate(d.lines):
            matched_any = False
            for topic, pat in topic_map.items():
                if re.search(pat, line, re.I if topics else 0):
                    matched_any = True
                    pool.append(Claim(id=f"C-{d.source_id}-{i:02d}-{topic}", topic=topic, text=line, kind=ClaimKind.FACT,
                                      evidence=[Evidence(source_id=d.source_id, url=d.url, quote=line)]))
            if ensure_nonempty and not matched_any and i < 3 and len(line) >= 20:
                pool.append(Claim(id=f"C-{d.source_id}-{i:02d}-company_background", topic="company_background", text=line, kind=ClaimKind.FACT,
                                  evidence=[Evidence(source_id=d.source_id, url=d.url, quote=line)]))
    return pool


def select(pool: list[Claim], store: EvidenceStore, per_topic: int, topics: dict[str, str] | None = None) -> list[Claim]:
    """Per topic: official sources first, then press newest-first, then stable id order."""
    topic_map = topics or TOPICS

    def key(c: Claim):
        d = store.docs[c.evidence[0].source_id]
        return (0 if d.source_type == "OFFICIAL" else 1, -(d.published_date.toordinal() if d.published_date else 0), c.id)

    out: list[Claim] = []
    for topic in topic_map:
        out += sorted((c for c in pool if c.topic == topic), key=key)[:per_topic]
    return out


def run_rules(
    pool: list[Claim],
    kinds: tuple[str, ...],
    official_only_store: EvidenceStore | None = None,
    rules: list[SignalRule] | None = None,
) -> list[tuple[SignalRule, list[str]]]:
    """Return (rule, basis claim ids) for every rule whose requirements are all matched by FACT claims in the pool."""
    rule_list = rules if rules is not None else RULES
    fired = []
    for r in rule_list:
        if r.kind not in kinds:
            continue
        basis: list[str] = []
        for pat in r.requires:
            hit = next((c for c in sorted(pool, key=lambda c: c.id) if re.search(pat, c.text, re.I)), None)
            if hit is None:
                break
            basis.append(hit.id)
        else:
            fired.append((r, basis))
    return fired


def to_opportunity(rule: SignalRule, basis: list[str]) -> Opportunity:
    return Opportunity(id=f"OPP-{rule.id}", title=rule.title, icp_capability=rule.capability, fit=rule.fit,  # type: ignore[arg-type]
                       rationale=rule.rationale, basis_claim_ids=basis, counter_considerations=rule.counter)
