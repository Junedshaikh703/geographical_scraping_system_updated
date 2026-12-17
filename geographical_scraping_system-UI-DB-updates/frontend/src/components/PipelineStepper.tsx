import { CheckCircle2, Clock, XCircle } from "lucide-react";
import { PIPELINE_STAGES, STAGE_LABELS, type StageState, type WorkflowDetail } from "../types";

interface PipelineStepperProps {
  run: WorkflowDetail;
  selectedStage: string | null;
  onSelectStage: (stage: string) => void;
}

function StageIcon({ status }: { status: StageState["status"] }) {
  switch (status) {
    case "COMPLETED":
      return <CheckCircle2 className="h-4 w-4 text-emerald-600" />;
    case "IN_PROGRESS":
      return <Clock className="h-4 w-4 text-sky-600" />;
    case "FAILED":
      return <XCircle className="h-4 w-4 text-rose-600" />;
    default:
      return <div className="h-3.5 w-3.5 rounded-full border-2 border-slate-300" />;
  }
}

export function PipelineStepper({ run, selectedStage, onSelectStage }: PipelineStepperProps) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
      <div className="mb-3 flex items-center justify-between">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
          Discovery Pipeline
        </span>
        <span className="text-xs text-slate-500">Click any stage to inspect execution &amp; output</span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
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
                  : status === "COMPLETED"
                    ? "border-emerald-200 bg-emerald-50/30 hover:border-emerald-300"
                    : status === "FAILED"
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
                {attempts} {attempts === 1 ? "run" : "runs"}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
