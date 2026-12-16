import { AlertTriangle, CheckCircle2, Clock, ShieldAlert, UserCheck, XCircle } from "lucide-react";
import { PIPELINE_STAGES, STAGE_LABELS, type StageState, type WorkflowDetail } from "../types";

interface PipelineStepperProps {
  run: WorkflowDetail;
  selectedStage: string | null;
  onSelectStage: (stage: string) => void;
}

function StageIcon({ status }: { status: StageState["status"] }) {
  switch (status) {
    case "APPROVED":
      return <CheckCircle2 className="h-4 w-4 text-emerald-600" />;
    case "IN_PROGRESS":
      return <Clock className="h-4 w-4 text-sky-600" />;
    case "NEEDS_HUMAN_REVIEW":
      return <AlertTriangle className="h-4 w-4 text-orange-600" />;
    case "FAILED":
      return <XCircle className="h-4 w-4 text-rose-600" />;
    default:
      return <div className="h-3.5 w-3.5 rounded-full border-2 border-slate-300" />;
  }
}

export function PipelineStepper({ run, selectedStage, onSelectStage }: PipelineStepperProps) {
  const finalReady = run.final_review?.ready_for_bda;

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
      <div className="mb-3 flex items-center justify-between">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
          Supervisor Pipeline & Review Gates
        </span>
        <span className="text-xs text-slate-500">Click any stage to inspect attempts & reviewer checks</span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
        {PIPELINE_STAGES.map((stageKey, idx) => {
          const st = run.stages[stageKey];
          const status = st?.status ?? "PENDING";
          const attempts = st?.attempts?.length ?? 0;
          const isSelected = selectedStage === stageKey;
          return (
            <button
              key={stageKey}
              type="button"
              onClick={() => onSelectStage(stageKey)}
              className={`flex flex-col items-start rounded-lg border p-2.5 text-left transition ${
                isSelected
                  ? "border-indigo-500 bg-indigo-50/60 ring-2 ring-indigo-500/20"
                  : status === "APPROVED"
                    ? "border-emerald-200 bg-emerald-50/30 hover:border-emerald-300"
                    : status === "FAILED" || status === "NEEDS_HUMAN_REVIEW"
                      ? "border-rose-200 bg-rose-50/40 hover:border-rose-300"
                      : "border-slate-200 bg-slate-50/50 hover:border-slate-300"
              }`}
            >
              <div className="flex w-full items-center justify-between">
                <span className="font-mono text-[10px] font-semibold text-slate-400">0{idx + 1}</span>
                <StageIcon status={status} />
              </div>
              <div className="mt-1.5 text-xs font-semibold text-slate-900">{STAGE_LABELS[stageKey]}</div>
              <div className="mt-1 text-[11px] text-slate-500">
                {attempts} {attempts === 1 ? "attempt" : "attempts"}
                {attempts > 1 ? " · reworked" : ""}
              </div>
            </button>
          );
        })}

        {/* Final Action Review */}
        <div
          className={`flex flex-col items-start rounded-lg border p-2.5 ${
            run.final_review
              ? finalReady
                ? "border-emerald-200 bg-emerald-50/30"
                : "border-orange-200 bg-orange-50/40"
              : "border-slate-200 bg-slate-50/50"
          }`}
        >
          <div className="flex w-full items-center justify-between">
            <span className="font-mono text-[10px] font-semibold text-slate-400">07</span>
            {run.final_review ? (
              finalReady ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              ) : (
                <ShieldAlert className="h-4 w-4 text-orange-600" />
              )
            ) : (
              <div className="h-3.5 w-3.5 rounded-full border-2 border-slate-300" />
            )}
          </div>
          <div className="mt-1.5 text-xs font-semibold text-slate-900">Final Review</div>
          <div className="mt-1 text-[11px] text-slate-500">
            {run.final_review ? (finalReady ? "Passed audit" : "Blocked") : "Pending"}
          </div>
        </div>

        {/* BDA HITL Gate */}
        <div
          className={`flex flex-col items-start rounded-lg border p-2.5 ${
            run.status === "APPROVED_BY_BDA"
              ? "border-emerald-300 bg-emerald-50/60"
              : run.status === "REJECTED_BY_BDA"
                ? "border-rose-300 bg-rose-50/60"
                : run.status === "AWAITING_BDA"
                  ? "border-amber-300 bg-amber-50/70"
                  : "border-slate-200 bg-slate-50/50"
          }`}
        >
          <div className="flex w-full items-center justify-between">
            <span className="font-mono text-[10px] font-semibold text-slate-400">HITL</span>
            <UserCheck
              className={`h-4 w-4 ${
                run.status === "APPROVED_BY_BDA"
                  ? "text-emerald-600"
                  : run.status === "AWAITING_BDA"
                    ? "text-amber-600"
                    : run.status === "REJECTED_BY_BDA"
                      ? "text-rose-600"
                      : "text-slate-400"
              }`}
            />
          </div>
          <div className="mt-1.5 text-xs font-semibold text-slate-900">BDA Gate</div>
          <div className="mt-1 text-[11px] text-slate-600">
            {run.status === "AWAITING_BDA"
              ? "Action needed"
              : run.status === "APPROVED_BY_BDA"
                ? "Approved"
                : run.status === "REJECTED_BY_BDA"
                  ? "Rejected"
                  : "Withheld"}
          </div>
        </div>
      </div>
    </div>
  );
}
