"""Base classes and shared evidence-verification helpers for working agents."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from pydantic import BaseModel

from ..config import Settings
from ..evidence import EvidenceStore
from ..llm import LLMProvider, NullProvider
from ..schemas import Claim, ClaimKind, Issue


@dataclass
class AgentContext:
    company: str
    website: str
    store: EvidenceStore
    settings: Settings
    llm: LLMProvider = field(default_factory=NullProvider)
    prior: dict[str, dict] = field(default_factory=dict)   # outputs of earlier stages
    city: str = ""
    industry: str = ""
    company_id: str = ""
    campaign_id: str = ""
    icp_id: str = ""
    icp_profile: dict = field(default_factory=dict)
    tenant_id: str = "default"


class WorkingAgent(ABC):
    name: str
    stage: str

    @abstractmethod
    def run(self, ctx: AgentContext, feedback: list[Issue]) -> BaseModel | dict:
        """Produce stage output."""


# ---- shared claim verification used by every reviewer (checks quotes against the evidence store) ----
def verify_claims(claims: list[Claim], ctx: AgentContext) -> tuple[list[Issue], int, int]:
    issues: list[Issue] = []
    facts = ok = 0
    ids = {c.id for c in claims}
    for c in claims:
        if c.kind == ClaimKind.FACT:
            facts += 1
            if not c.evidence:
                issues.append(Issue(code="UNSUPPORTED_CLAIM", severity="critical", claim_id=c.id, message="FACT claim has no evidence."))
                continue
            good = True
            for ev in c.evidence:
                if ctx.store.get(ev.source_id) is None:
                    issues.append(Issue(code="UNKNOWN_SOURCE", severity="critical", claim_id=c.id, message=f"Source {ev.source_id} is not in the evidence store."))
                    good = False
                elif not ctx.store.url_known(ev.source_id, ev.url):
                    issues.append(Issue(code="URL_MISMATCH", severity="critical", claim_id=c.id, message=f"URL {ev.url} does not match source {ev.source_id}."))
                    good = False
                elif not ctx.store.has_quote(ev.source_id, ev.quote):
                    issues.append(Issue(code="UNSUPPORTED_QUOTE", severity="critical", claim_id=c.id, message=f"Quote not found in {ev.source_id}: {ev.quote[:80]!r}"))
                    good = False
            if good:
                miss = claim_entailed(c)
                if miss:
                    issues.append(Issue(code="CLAIM_NOT_ENTAILED", severity="critical", claim_id=c.id, message=f"Claim text mentions {miss} which its quote does not contain."))
                    good = False
            ok += good
        elif c.kind == ClaimKind.INFERENCE:
            if not c.basis_claim_ids:
                issues.append(Issue(code="INFERENCE_WITHOUT_BASIS", severity="major", claim_id=c.id, message="Inference does not cite basis claims."))
            for b in c.basis_claim_ids:
                if b not in ids:
                    issues.append(Issue(code="DANGLING_BASIS", severity="major", claim_id=c.id, message=f"Basis claim {b} not present in output."))
    return issues, facts, ok


_NUM = re.compile(r"\d[\d,.]*")
_PROPER = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][A-Za-z0-9]{2,})\b")


def claim_entailed(c: Claim) -> list[str]:
    """Heuristic guard: every number and mid-sentence proper noun in the claim text must occur in its quote.
    Catches a real quote attached to a different (e.g. wrong-year / wrong-name) claim. Not a full entailment check."""
    q = norm_q(c.evidence[0].quote) if c.evidence else ""
    miss = [n.rstrip(".,") for n in _NUM.findall(c.text) if n.rstrip(".,") not in q]
    miss += [w for w in _PROPER.findall(c.text) if w.lower() not in q]
    return sorted(set(miss))


def norm_q(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("*", "")).lower()


def ids_of(claims: list[Claim]) -> set[str]:
    return {c.id for c in claims}


HEDGES = re.compile(r"\b(may|might|could|likely|suggests?|potential(?:ly)?|appears?|possibl[ey]|plausible|consistent with|impl(?:y|ies)|would)\b", re.I)
ABSOLUTES = re.compile(r"\b(will definitely|definitely|guaranteed|certainly|undoubtedly|always|never|will certainly|is certain to|has confirmed demand|proven demand)\b", re.I)
