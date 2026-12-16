"""E. Evaluation metrics are computed from the real run and must be internally consistent."""
from app.cde.metrics import compute_metrics


def test_metrics_on_real_run(real_run):
    eng, wf = real_run
    m = compute_metrics(wf, eng.db.events(wf.run_id), eng._ctx(wf), eng.llm.usage)
    assert m["agent_task_success_rate"] == 1.0 and m["review_approval_rate"] == 1.0
    assert m["unsupported_claim_rate"] == 0.0 and m["fact_claims_reverified"] > 100
    assert m["research_completeness"]["ratio"] == 1.0
    assert m["workflow_completed"] and m["stages_approved"] == "6/6"
    assert m["qualification_consistency"]["consistent"] and m["qualification_consistency"]["stdev"] == 0
    assert m["tokens_and_cost"]["llm_calls"] == 0
