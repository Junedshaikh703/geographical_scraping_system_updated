"""Persistence (SQLAlchemy: unified Dakini SQLite by default, PostgreSQL via DATABASE_URL) + structured event log."""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Column, DateTime, Float, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Session

from .schemas import WorkflowState


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class RunRow(Base):
    __tablename__ = "cde_runs"
    run_id = Column(String(64), primary_key=True)
    company_id = Column(String(128), index=True, default="")
    company = Column(String(256), default="")
    website = Column(String(512), default="")
    city = Column(String(128), default="")
    industry = Column(String(128), default="")
    status = Column(String(32), index=True)
    reported_score = Column(Float, nullable=True)
    reported_tier = Column(String(64), default="")
    state_json = Column(Text)
    updated_at = Column(DateTime)


class EventRow(Base):
    __tablename__ = "cde_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(64), index=True)
    ts = Column(DateTime)
    type = Column(String(48))
    stage = Column(String(32))
    agent = Column(String(64))
    payload = Column(Text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        d = {"ts": datetime.now(timezone.utc).isoformat(), "level": record.levelname, "msg": record.getMessage()}
        d.update(getattr(record, "ctx", {}))
        return json.dumps(d, default=str)


def get_logger(name: str = "cde") -> logging.Logger:
    log = logging.getLogger(name)
    if not log.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(JsonFormatter())
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log


def _extract_score_and_tier(wf: WorkflowState) -> tuple[float | None, str]:
    rep = wf.stages.get("reporting")
    qual = wf.stages.get("qualification")
    rep_out = rep.approved_output if rep and rep.approved_output else {}
    qual_out = qual.approved_output if qual and qual.approved_output else {}
    score = rep_out.get("reported_score") if rep_out else qual_out.get("total_score")
    tier = (rep_out.get("reported_tier") if rep_out else qual_out.get("tier")) or ""
    return (float(score) if score is not None else None), str(tier)


class Store:
    def __init__(self, database_url: str, runs_dir: str = "data/cde_runs"):
        if database_url.startswith("sqlite:///"):
            Path(database_url.replace("sqlite:///", "", 1)).parent.mkdir(parents=True, exist_ok=True)
        self.database_url = database_url
        self.engine = create_engine(database_url)
        Base.metadata.create_all(self.engine)
        self.runs_dir = Path(runs_dir)
        self.log = get_logger()

    def close(self) -> None:
        self.engine.dispose()

    # ---- state ----
    def save(self, wf: WorkflowState) -> None:
        score, tier = _extract_score_and_tier(wf)
        now = _utcnow()
        with Session(self.engine) as s:
            row = s.get(RunRow, wf.run_id) or RunRow(run_id=wf.run_id)
            row.company_id = wf.company_id or ""
            row.company = wf.company
            row.website = wf.website
            row.city = wf.city or ""
            row.industry = wf.industry or ""
            row.status = wf.status
            row.reported_score = score
            row.reported_tier = tier
            row.state_json = wf.model_dump_json()
            row.updated_at = now
            s.add(row)
            s.commit()

        # Mirror to Supabase if enabled
        try:
            from app.config import USE_SUPABASE
            if USE_SUPABASE:
                from app.services.supabase_client import SUPABASE_CLIENT
                if SUPABASE_CLIENT.is_configured:
                    SUPABASE_CLIENT.upsert_cde_run({
                        "run_id": wf.run_id,
                        "company_id": wf.company_id or "",
                        "company": wf.company,
                        "website": wf.website,
                        "city": wf.city or "",
                        "industry": wf.industry or "",
                        "status": wf.status,
                        "reported_score": score,
                        "reported_tier": tier,
                        "state_json": wf.model_dump_json(),
                        "updated_at": now.isoformat(),
                    })
        except Exception:
            pass

    def load(self, run_id: str) -> WorkflowState | None:
        with Session(self.engine) as s:
            row = s.get(RunRow, run_id)
            return WorkflowState.model_validate_json(row.state_json) if row else None

    def list_runs(self, company_id: str | None = None) -> list[WorkflowState]:
        with Session(self.engine) as s:
            stmt = select(RunRow)
            if company_id:
                stmt = stmt.where(RunRow.company_id == company_id)
            rows = s.execute(stmt.order_by(RunRow.updated_at.desc())).scalars().all()
            return [WorkflowState.model_validate_json(r.state_json) for r in rows]

    # ---- events / trace ----
    def event(self, run_id: str, type_: str, stage: str | None = None, agent: str | None = None, **payload) -> None:
        now = _utcnow()
        payload_str = json.dumps(payload, default=str)
        with Session(self.engine) as s:
            s.add(EventRow(run_id=run_id, ts=now, type=type_, stage=stage, agent=agent, payload=payload_str))
            s.commit()
        rec = {"run_id": run_id, "event": type_, "stage": stage, "agent": agent, **payload}
        self.log.info(type_, extra={"ctx": rec})
        d = self.runs_dir / run_id
        d.mkdir(parents=True, exist_ok=True)
        with (d / "trace.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": now.isoformat() + "Z", **rec}, default=str) + "\n")

    def events(self, run_id: str) -> list[dict]:
        with Session(self.engine) as s:
            rows = s.execute(select(EventRow).where(EventRow.run_id == run_id).order_by(EventRow.id)).scalars().all()
            return [{"ts": r.ts.isoformat(), "type": r.type, "stage": r.stage, "agent": r.agent, **json.loads(r.payload)} for r in rows]
