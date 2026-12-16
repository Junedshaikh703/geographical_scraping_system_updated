"""Human-in-the-loop: final review gating, BDA decisions, action gate."""
import re
from pathlib import Path

import pytest

from app.cde.hitl import ActionGate, ApprovalRequired
from app.cde.schemas import BDADecision


def started(eng, rid):
    return eng.start("Sarvam AI", "https://www.sarvam.ai/", run_id=rid)


def test_run_pauses_at_awaiting_bda_and_does_nothing_further(make_engine):
    eng = make_engine(); wf = started(eng, "h1")
    assert wf.status == "AWAITING_BDA" and wf.bda_decisions == []
    assert eng.resume("h1").status == "AWAITING_BDA"     # resume does not self-approve


def test_bda_approve_with_step_level_decisions(make_engine):
    eng = make_engine(); started(eng, "h2")
    wf = eng.submit_bda_decision("h2", BDADecision(decision="APPROVE", actor="SIMULATED_BDA(test)", next_step_decisions={"NS-1": True, "NS-2": False}))
    assert wf.status == "APPROVED_BY_BDA" and wf.bda_decisions[-1].actor == "SIMULATED_BDA(test)"


def test_bda_reject(make_engine):
    eng = make_engine(); started(eng, "h3")
    assert eng.submit_bda_decision("h3", BDADecision(decision="REJECT", actor="SIMULATED_BDA(test)", comments="not relevant")).status == "REJECTED_BY_BDA"


def test_bda_request_modifications_reruns_reporting_and_returns_to_bda(make_engine):
    eng = make_engine(); started(eng, "h4")
    wf = eng.submit_bda_decision("h4", BDADecision(decision="REQUEST_MODIFICATIONS", actor="SIMULATED_BDA(test)", comments="Emphasise the partner route"))
    assert wf.status == "AWAITING_BDA" and wf.bda_cycles == 1
    rep = wf.stages["reporting"]
    assert len(rep.attempts) == 2 and "BDA Review Notes" in rep.approved_output["markdown"] and "Emphasise the partner route" in rep.approved_output["markdown"]
    assert len(wf.stages["research"].attempts) == 1       # earlier stages not re-run
    assert len(wf.final_review_attempts) == 2             # final review ran again before returning to BDA


def test_bda_modification_cycle_limit(make_engine, settings):
    s = settings.model_copy(update={"max_bda_cycles": 1})
    eng = make_engine(settings=s); started(eng, "h5")
    eng.submit_bda_decision("h5", BDADecision(decision="REQUEST_MODIFICATIONS", actor="t", comments="a"))
    wf = eng.submit_bda_decision("h5", BDADecision(decision="REQUEST_MODIFICATIONS", actor="t", comments="b"))
    assert wf.status == "NEEDS_HUMAN_REVIEW" and wf.open_issues[0].code == "BDA_CYCLE_LIMIT"


def test_decision_rejected_when_not_awaiting(make_engine):
    eng = make_engine(); started(eng, "h6")
    eng.submit_bda_decision("h6", BDADecision(decision="APPROVE", actor="t"))
    with pytest.raises(ValueError):
        eng.submit_bda_decision("h6", BDADecision(decision="APPROVE", actor="t"))


def test_action_gate_blocks_until_report_and_step_approved(make_engine):
    eng = make_engine(); wf = started(eng, "h7")
    sent = []
    gate = ActionGate({"NS-1": lambda w: sent.append("x") or "done"})
    with pytest.raises(ApprovalRequired):
        gate.execute(wf, "NS-1", "bda")                    # report not yet approved
    wf = eng.submit_bda_decision("h7", BDADecision(decision="APPROVE", actor="t", next_step_decisions={"NS-1": True}))
    assert gate.execute(wf, "NS-1", "bda") == "done" and sent == ["x"]
    with pytest.raises(ApprovalRequired):
        gate.execute(wf, "NS-2", "bda")                    # step not individually approved
    with pytest.raises(ApprovalRequired):
        ActionGate({}).execute(wf, "NS-1", "bda")          # no automated handler => manual action only


def test_no_outreach_code_exists_in_package():
    src = "\n".join(p.read_text() for p in (Path(__file__).resolve().parents[2] / "app" / "cde").glob("**/*.py"))
    assert not re.search(r"smtplib|sendmail|sendgrid|mailgun|twilio|\.send_message|linkedin\.com/messaging", src, re.I)
