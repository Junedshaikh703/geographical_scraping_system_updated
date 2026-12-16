import { useEffect, useState } from "react";
import { CheckCircle2, RotateCcw, Send, ShieldCheck, UserCheck, XCircle } from "lucide-react";
import { getStageOutput, PIPELINE_STAGES, STAGE_LABELS, type ReportOutput, type WorkflowDetail } from "../types";

interface BdaGateTabProps {
  run: WorkflowDetail;
  submitting: boolean;
  error: string | null;
  onSubmitDecision: (payload: {
    decision: "APPROVE" | "REJECT" | "REQUEST_MODIFICATIONS";
    actor: string;
    comments: string;
    rework_stage: string | null;
    next_step_decisions: Record<string, boolean>;
  }) => Promise<void>;
  onExecuteAction?: (stepId: string, actor: string) => Promise<void>;
}

export function BdaGateTab({ run, submitting, error, onSubmitDecision, onExecuteAction }: BdaGateTabProps) {
  const reportingOut = getStageOutput<ReportOutput>(run, "reporting");
  const nextSteps = reportingOut?.next_steps ?? [];

  const [actor, setActor] = useState("BDA Lead");
  const [comments, setComments] = useState("");
  const [reworkStage, setReworkStage] = useState("reporting");
  const [stepDecisions, setStepDecisions] = useState<Record<string, boolean>>({});

  useEffect(() => {
    const init: Record<string, boolean> = {};
    for (const ns of nextSteps) {
      init[ns.id] = false;
    }
    setStepDecisions(init);
  }, [run.run_id, nextSteps.length]);

  const isAwaiting = run.status === "AWAITING_BDA";

  const toggleStep = (id: string) => {
    setStepDecisions((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const handleAction = async (decision: "APPROVE" | "REJECT" | "REQUEST_MODIFICATIONS") => {
    if (!actor.trim()) return;
    await onSubmitDecision({
      decision,
      actor: actor.trim(),
      comments: comments.trim(),
      rework_stage: decision === "REQUEST_MODIFICATIONS" ? reworkStage : null,
      next_step_decisions: stepDecisions,
    });
  };

  return (
    <div className="space-y-6">
      {/* Final Action Review Audit Summary */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-indigo-600" />
            <h3 className="text-sm font-semibold text-slate-900">Final Action Review Audit</h3>
          </div>
          {run.final_review && (
            <span
              className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                run.final_review.ready_for_bda
                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                  : "border-rose-200 bg-rose-50 text-rose-700"
              }`}
            >
              {run.final_review.ready_for_bda ? "Ready for BDA" : "Blocked"}
            </span>
          )}
        </div>

        {run.final_review ? (
          <div className="mt-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(run.final_review.stage_summary).map(([stage, summary]) => (
              <div key={stage} className="rounded-lg border border-slate-200 bg-slate-50/60 p-3">
                <div className="font-mono text-[11px] font-semibold uppercase text-slate-500">{stage}</div>
                <div className="mt-1 text-xs text-slate-700">{summary}</div>
              </div>
            ))}
          </div>
        ) : (
          <p className="mt-2 text-xs text-slate-500">Final Action Review has not completed for this run.</p>
        )}
      </div>

      {/* BDA Authority Controls */}
      <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4">
          <div>
            <div className="flex items-center gap-2">
              <UserCheck className="h-4 w-4 text-amber-600" />
              <h3 className="text-base font-semibold text-slate-900">BDA Decision & Next-Step Gate</h3>
            </div>
            <p className="mt-1 text-xs text-slate-600">
              No outreach or consequential action is executed automatically. Each next step requires explicit BDA sign-off.
            </p>
          </div>
          <div className="font-mono text-xs text-slate-500">Modification cycles used: {run.bda_cycles}</div>
        </div>

        {nextSteps.length > 0 && (
          <div className="mt-5">
            <div className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Proposed Next Steps (Per-Step Approval)
            </div>
            <div className="mt-2.5 space-y-2">
              {nextSteps.map((ns) => (
                <label
                  key={ns.id}
                  className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition ${
                    stepDecisions[ns.id]
                      ? "border-emerald-300 bg-emerald-50/50"
                      : "border-slate-200 bg-slate-50/50 hover:border-slate-300"
                  } ${!isAwaiting ? "pointer-events-none opacity-75" : ""}`}
                >
                  <input
                    type="checkbox"
                    disabled={!isAwaiting}
                    checked={Boolean(stepDecisions[ns.id])}
                    onChange={() => toggleStep(ns.id)}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                  />
                  <div className="flex-1 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-semibold text-slate-900">{ns.id}</span>
                      {ns.requires_bda_approval && (
                        <span className="rounded bg-slate-200/70 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                          Requires BDA Approval
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-slate-700">{ns.action}</p>
                  </div>
                </label>
              ))}
            </div>
          </div>
        )}

        {isAwaiting ? (
          <div className="mt-6 space-y-4 border-t border-slate-100 pt-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                  BDA Actor Identifier
                </label>
                <input
                  type="text"
                  value={actor}
                  onChange={(e) => setActor(e.target.value)}
                  placeholder="Your name or BDA ID"
                  className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Rework Target Stage (if requesting modifications)
                </label>
                <select
                  value={reworkStage}
                  onChange={(e) => setReworkStage(e.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
                >
                  {PIPELINE_STAGES.map((st) => (
                    <option key={st} value={st}>
                      {STAGE_LABELS[st]} ({st})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                BDA Comments / Modification Instructions
              </label>
              <textarea
                rows={3}
                value={comments}
                onChange={(e) => setComments(e.target.value)}
                placeholder="Rationale for approval, rejection, or specific instructions for rework..."
                className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
              />
            </div>

            {error && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                {error}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <button
                type="button"
                disabled={submitting || !actor.trim()}
                onClick={() => handleAction("APPROVE")}
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow-xs hover:bg-emerald-700 disabled:opacity-50"
              >
                <CheckCircle2 className="h-4 w-4" />
                Approve Report & Selected Steps
              </button>

              <button
                type="button"
                disabled={submitting || !actor.trim()}
                onClick={() => handleAction("REQUEST_MODIFICATIONS")}
                className="inline-flex items-center gap-2 rounded-lg border border-amber-300 bg-amber-50 px-4 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50"
              >
                <RotateCcw className="h-4 w-4" />
                Request Modifications
              </button>

              <button
                type="button"
                disabled={submitting || !actor.trim()}
                onClick={() => handleAction("REJECT")}
                className="inline-flex items-center gap-2 rounded-lg border border-rose-300 bg-rose-50 px-4 py-2 text-xs font-semibold text-rose-800 hover:bg-rose-100 disabled:opacity-50"
              >
                <XCircle className="h-4 w-4" />
                Reject Lead
              </button>
            </div>
          </div>
        ) : (
          <div className="mt-5 space-y-3">
            <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600">
              BDA decisions are only accepted while the run status is <span className="font-mono font-semibold">AWAITING_BDA</span>. Current status:{" "}
              <span className="font-mono font-semibold">{run.status}</span>.
            </div>
            {run.status === "APPROVED_BY_BDA" &&
              onExecuteAction &&
              Boolean(run.bda_decisions[run.bda_decisions.length - 1]?.next_step_decisions?.["NS-CRM"]) && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50/70 px-4 py-3">
                  <div className="text-xs text-emerald-950">
                    <span className="font-semibold">NS-CRM approved by BDA:</span> Push this enriched lead &amp; qualification report to registered Dakini CRM destinations.
                  </div>
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => void onExecuteAction("NS-CRM", actor.trim() || "BDA Lead")}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" />
                    Execute ActionGate: Sync to CRM
                  </button>
                </div>
              )}
            {run.executed_actions && run.executed_actions.length > 0 && (
              <div className="rounded-lg border border-slate-200 bg-white p-3.5 text-xs">
                <div className="font-semibold text-slate-800">Executed ActionGate Dispatches</div>
                <ul className="mt-2 space-y-1.5 text-slate-600">
                  {run.executed_actions.map((act, i) => (
                    <li key={i} className="font-mono text-[11px]">
                      [{act.step_id}] ({act.actor}) — {act.message}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Decision History */}
      {run.bda_decisions.length > 0 && (
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h3 className="text-sm font-semibold text-slate-900">BDA Decision History</h3>
          <div className="mt-3 space-y-3">
            {run.bda_decisions.map((dec, idx) => (
              <div key={idx} className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-semibold text-slate-900">{dec.decision}</span>
                    <span className="text-slate-500">by {dec.actor}</span>
                    {dec.rework_stage && (
                      <span className="rounded bg-amber-100 px-1.5 py-0.5 font-mono text-[10px] text-amber-800">
                        rework → {dec.rework_stage}
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-[11px] text-slate-400">
                    {new Date(dec.at).toLocaleString()}
                  </span>
                </div>
                {dec.comments && <p className="mt-1.5 text-slate-700">{dec.comments}</p>}
                {Object.keys(dec.next_step_decisions).length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {Object.entries(dec.next_step_decisions).map(([sid, ok]) => (
                      <span
                        key={sid}
                        className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                          ok
                            ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                            : "border-slate-200 bg-white text-slate-500"
                        }`}
                      >
                        {sid}: {ok ? "APPROVED" : "NOT APPROVED"}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
