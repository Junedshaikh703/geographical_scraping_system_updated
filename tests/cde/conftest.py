"""Shared fixtures. REAL = the Sarvam evidence corpus retrieved on 2026-12-03. Anything built in tests by mutation or
stub is explicitly labelled MOCK in the test name/docstring."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from app.cde.agents.base import AgentContext
from app.cde.config import Settings
from app.cde.evidence import EvidenceStore
from app.cde.schemas import STAGES
from app.cde.store import Store
from app.cde.supervisor import Engine

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "data" / "evidence" / "sarvam"


@pytest.fixture
def settings(tmp_path):
    return Settings(corpus_dir=str(ROOT / "data" / "evidence"), runs_dir=str(tmp_path / "runs"), database_url=f"sqlite:///{tmp_path}/t.db",
                    default_max_retries=2)


@pytest.fixture
def real_store():
    return EvidenceStore.from_dir(CORPUS)


@pytest.fixture
def make_engine(settings, real_store):
    def _make(**kw):
        s = kw.pop("settings", settings)
        ev = kw.pop("evidence", real_store)
        return Engine(s, Store(s.database_url, s.runs_dir), evidence=ev, **kw)
    return _make


@pytest.fixture(scope="module")
def real_run(tmp_path_factory):
    """One full real run on the Sarvam corpus, shared by tests that only read it."""
    d = tmp_path_factory.mktemp("real")
    s = Settings(corpus_dir=str(ROOT / "data" / "evidence"), runs_dir=str(d / "runs"), database_url=f"sqlite:///{d}/r.db")
    eng = Engine(s, Store(s.database_url, s.runs_dir))
    wf = eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id="real-shared")
    return eng, wf


@pytest.fixture
def prior(real_run):
    """Approved outputs of every stage from the real run (deep copy, safe to mutate in tests => MOCK mutation)."""
    _, wf = real_run
    return {s: copy.deepcopy(wf.stages[s].approved_output) for s in STAGES}


@pytest.fixture
def ctx_for(settings, real_store, prior):
    def _ctx(stage: str, store=None):
        upto = STAGES[: STAGES.index(stage)]
        return AgentContext("Sarvam AI", "https://www.sarvam.ai/", store or real_store, settings, prior={s: copy.deepcopy(prior[s]) for s in upto})
    return _ctx
