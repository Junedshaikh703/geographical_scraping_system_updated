"""Evidence store: the only source of truth that reviewers check claims against."""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel


def norm(s: str) -> str:
    """Normalise for quote matching: drop markdown emphasis, unify quotes/whitespace, lowercase."""
    s = s.replace("*", "").replace("“", '"').replace("”", '"').replace("’", "'")
    return re.sub(r"\s+", " ", s).strip().lower()


class EvidenceDoc(BaseModel):
    source_id: str
    url: str
    title: str
    publisher: str
    source_type: Literal["OFFICIAL", "PRESS", "AGGREGATOR", "OTHER"]
    published_date: date | None = None
    retrieved_at: datetime
    retrieval_method: str
    fidelity_note: str = ""
    text: str

    @property
    def lines(self) -> list[str]:
        return [l.strip() for l in self.text.splitlines() if l.strip()]


class SourceUnavailable(Exception):
    pass


class EvidenceStore:
    def __init__(self, docs: list[EvidenceDoc], unavailable: dict[str, str] | None = None):
        self.docs = {d.source_id: d for d in docs}
        self.unavailable = unavailable or {}  # source_id/url -> reason (e.g. fetch failed)

    @classmethod
    def from_dir(cls, path: str | Path) -> "EvidenceStore":
        path = Path(path)
        if not path.exists():
            raise SourceUnavailable(f"Evidence directory not found: {path}")
        docs = [EvidenceDoc.model_validate(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(path.glob("*.json"))]
        return cls(docs)

    def get(self, source_id: str) -> EvidenceDoc | None:
        return self.docs.get(source_id)

    def url_known(self, source_id: str, url: str) -> bool:
        d = self.docs.get(source_id)
        return d is not None and d.url == url

    def has_quote(self, source_id: str, quote: str) -> bool:
        d = self.docs.get(source_id)
        if d is None or len(quote.strip()) < 10:
            return False
        return norm(quote) in norm(d.text)

    def official(self) -> list[EvidenceDoc]:
        return [d for d in self.docs.values() if d.source_type == "OFFICIAL"]

    def restricted(self, source_ids: set[str]) -> "EvidenceStore":
        return EvidenceStore([d for d in self.docs.values() if d.source_id in source_ids], self.unavailable)
