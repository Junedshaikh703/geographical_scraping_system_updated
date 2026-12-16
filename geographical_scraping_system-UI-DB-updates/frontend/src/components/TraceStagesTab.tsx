import { useState } from "react";
import { Activity, CheckCircle2, ChevronDown, ChevronRight, Gauge, Terminal, XCircle } from "lucide-react";
import {
  PIPELINE_STAGES,
  STAGE_LABELS,
  type RunMetrics,
  type TraceEvent,
  type WorkflowDetail,
} from "../types";
import { StageStatusBadge } from "./StatusBadge";

interface TraceStagesTabProps {
  run: WorkflowDetail;
  trace: TraceEvent[];
  metrics: RunMetrics | null;
  selectedStage: string;
  onSelectStage: (stage: string) => void;
}

export function TraceStagesTab({
  run,
  trace,
  metrics,
  selectedStage,
  onSelectStage,
}: TraceStagesTabProps) {
  const [subView, setSubView] = useState<"stages" | "metrics" | "trace">("stages");
  const [expandedJson, setExpandedJson] = useState<Record<number, boolean>>({});
  const [traceFilter, setTraceFilter] = useState<string>("ALL");

  const stageState = run.stages[selectedStage];
  const filteredTrace =
    traceFilter === "ALL" ? trace : trace.filter((ev) => ev.stage === traceFilter || ev.type === traceFilter);

  return (
    <div className="space-y-5">
      {/* Sub-navigation */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => setSubView("stages")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              subView === "stages" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <Activity className="h-3.5 w-3.5" />
            Stage Attempts & Reviews
          </button>
          <button
            type="button"
            onClick={() => setSubView("metrics")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              subView === "metrics" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <Gauge className="h-3.5 w-3.5" />
            Evaluation Metrics
          </button>
          <button
            type="button"
            onClick={() => setSubView("trace")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              subView === "trace" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <Terminal className="h-3.5 w-3.5" />
            Event Trace ({trace.length})
          </button>
        </div>
      </div>

      {subView === "stages" && (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2">
            {PIPELINE_STAGES.map((stKey) => {
              const st = run.stages[stKey];
              const active = selectedStage === stKey;
              return (
                <button
                  key={stKey}
                  type="button"
                  onClick={() => onSelectStage(stKey)}
                  className={`inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition ${
                    active
                      ? "border-indigo-500 bg-indigo-50 text-indigo-900 ring-2 ring-indigo-500/20"
                      : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  <span>{STAGE_LABELS[stKey]}</span>
                  {st && <StageStatusBadge status={st.status} />}
                </button>
              );
            })}
          </div>

          {stageState ? (
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4">
                <div>
                  <h3 className="text-base font-semibold text-slate-900">
                    {STAGE_LABELS[selectedStage] ?? selectedStage}
                  </h3>
                  <p className="mt-0.5 text-xs text-slate-500">
                    {stageState.attempts.length} attempt(s) · Max retries: {stageState.max_retries}
                    {stageState.failure_reason ? ` · Failure: ${stageState.failure_reason}` : ""}
                  </p>
                </div>
                <StageStatusBadge status={stageState.status} />
              </div>

              <div className="mt-4 space-y-4">
                {stageState.attempts.map((att) => {
                  const showRaw = Boolean(expandedJson[att.n]);
                  return (
                    <div key={att.n} className="rounded-lg border border-slate-200 bg-slate-50/50 p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs font-bold text-slate-900">Attempt #{att.n}</span>
                          {att.review && (
                            <span
                              className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${
                                att.review.decision === "APPROVED"
                                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                                  : "border-amber-200 bg-amber-50 text-amber-800"
                              }`}
                            >
                              {att.review.decision === "APPROVED" ? (
                                <CheckCircle2 className="h-3 w-3" />
                              ) : (
                                <XCircle className="h-3 w-3" />
                              )}
                              {att.review.decision}
                            </span>
                          )}
                        </div>
                        <div className="font-mono text-[11px] text-slate-500">
                          Work: {att.work_seconds}s · Review: {att.review_seconds}s
                        </div>
                      </div>

                      {att.error && (
                        <div className="mt-2 rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                          Agent Error: {att.error}
                        </div>
                      )}

                      {att.review && (
                        <div className="mt-3 rounded-lg border border-slate-200 bg-white p-3 text-xs">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-semibold text-slate-800">
                              Reviewer: <span className="font-mono">{att.review.reviewer}</span>
                            </span>
                            <span className="text-slate-500">{att.review.summary}</span>
                          </div>
                          {att.review.checks_passed.length > 0 && (
                            <div className="mt-2 flex flex-wrap gap-1.5">
                              {att.review.checks_passed.map((chk) => (
                                <span
                                  key={chk}
                                  className="rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 font-mono text-[10px] text-emerald-700"
                                >
                                  ✓ {chk}
                                </span>
                              ))}
                            </div>
                          )}
                          {att.review.issues.length > 0 && (
                            <div className="mt-2 space-y-1">
                              {att.review.issues.map((iss, i) => (
                                <div
                                  key={i}
                                  className="rounded border border-amber-200 bg-amber-50/70 px-2.5 py-1.5 text-[11px] text-amber-950"
                                >
                                  <span className="font-mono font-semibold">
                                    [{iss.severity}] {iss.code}
                                  </span>
                                  : {iss.message}
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}

                      {att.output && (
                        <div className="mt-3">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedJson((prev) => ({ ...prev, [att.n]: !prev[att.n] }))
                            }
                            className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-700"
                          >
                            {showRaw ? (
                              <ChevronDown className="h-3.5 w-3.5" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5" />
                            )}
                            {showRaw ? "Hide Structured Output JSON" : "Inspect Structured Output JSON"}
                          </button>
                          {showRaw && (
                            <pre className="mt-2 max-h-96 overflow-auto rounded-lg bg-slate-950 p-3.5 font-mono text-[11px] leading-relaxed text-slate-100">
                              {JSON.stringify(att.output, null, 2)}
                            </pre>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
                {stageState.attempts.length === 0 && (
                  <p className="text-xs text-slate-500">No attempts recorded for this stage yet.</p>
                )}
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-xs text-slate-500">
              Select a stage to inspect.
            </div>
          )}
        </div>
      )}

      {subView === "metrics" && (
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
          {metrics ? (
            <div className="space-y-6">
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <MetricBox
                  label="Task Success Rate"
                  value={
                    metrics.agent_task_success_rate !== null
                      ? `${Math.round(metrics.agent_task_success_rate * 100)}%`
                      : "—"
                  }
                />
                <MetricBox
                  label="First-Pass Approval"
                  value={
                    metrics.first_pass_approval_rate !== null
                      ? `${Math.round(metrics.first_pass_approval_rate * 100)}%`
                      : "—"
                  }
                />
                <MetricBox
                  label="Unsupported Claim Rate"
                  value={
                    metrics.unsupported_claim_rate !== null
                      ? `${(metrics.unsupported_claim_rate * 100).toFixed(2)}%`
                      : "—"
                  }
                />
                <MetricBox
                  label="Total Agent Time"
                  value={`${metrics.latency_seconds.total_agent_seconds}s`}
                />
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                <div className="rounded-lg border border-slate-200 p-4 text-xs">
                  <div className="font-semibold text-slate-900">Source Coverage & Completeness</div>
                  <dl className="mt-3 space-y-2">
                    <div className="flex justify-between">
                      <dt className="text-slate-500">Fact claims with verified quote</dt>
                      <dd className="font-mono font-semibold text-slate-900">
                        {metrics.source_coverage.fact_claims_with_verified_quote}
                      </dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-slate-500">2+ source corroboration</dt>
                      <dd className="font-mono font-semibold text-slate-900">
                        {metrics.source_coverage.claims_corroborated_by_2plus_sources}
                      </dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-slate-500">Distinct sources cited</dt>
                      <dd className="font-mono font-semibold text-slate-900">
                        {metrics.source_coverage.distinct_sources_cited}
                      </dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-slate-500">Research topics covered</dt>
                      <dd className="font-mono font-semibold text-slate-900">
                        {metrics.research_completeness.topics_covered}
                      </dd>
                    </div>
                  </dl>
                </div>

                <div className="rounded-lg border border-slate-200 p-4 text-xs">
                  <div className="font-semibold text-slate-900">Consistency & LLM Cost</div>
                  <dl className="mt-3 space-y-2">
                    {metrics.qualification_consistency && (
                      <>
                        <div className="flex justify-between">
                          <dt className="text-slate-500">Shuffle consistency ({metrics.qualification_consistency.runs}x)</dt>
                          <dd className="font-mono font-semibold text-emerald-700">
                            {metrics.qualification_consistency.consistent ? "Consistent (0 stdev)" : "Variance detected"}
                          </dd>
                        </div>
                      </>
                    )}
                    <div className="flex justify-between">
                      <dt className="text-slate-500">LLM calls</dt>
                      <dd className="font-mono font-semibold text-slate-900">
                        {metrics.tokens_and_cost.llm_calls}
                      </dd>
                    </div>
                    {metrics.tokens_and_cost.note && (
                      <p className="pt-1 text-[11px] text-slate-500">{metrics.tokens_and_cost.note}</p>
                    )}
                  </dl>
                </div>
              </div>
            </div>
          ) : (
            <p className="text-center text-xs text-slate-500">
              Metrics are unavailable for this run (evidence store may be unavailable).
            </p>
          )}
        </div>
      )}

      {subView === "trace" && (
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900">Chronological Audit Trace</h3>
            <select
              value={traceFilter}
              onChange={(e) => setTraceFilter(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-700"
            >
              <option value="ALL">All Stages & Events</option>
              {PIPELINE_STAGES.map((st) => (
                <option key={st} value={st}>
                  Stage: {st}
                </option>
              ))}
            </select>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-[11px] uppercase text-slate-500">
                  <th className="py-2 pr-3">Timestamp</th>
                  <th className="py-2 pr-3">Event</th>
                  <th className="py-2 pr-3">Stage</th>
                  <th className="py-2 pr-3">Agent</th>
                  <th className="py-2">Payload</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredTrace.map((ev, i) => {
                  const { ts, type, stage, agent, ...rest } = ev;
                  return (
                    <tr key={i} className="hover:bg-slate-50/70">
                      <td className="py-2 pr-3 font-mono text-[11px] whitespace-nowrap text-slate-500">
                        {new Date(ts).toLocaleTimeString()}
                      </td>
                      <td className="py-2 pr-3 font-mono font-semibold text-slate-800">{type}</td>
                      <td className="py-2 pr-3 font-mono text-slate-600">{stage ?? "—"}</td>
                      <td className="py-2 pr-3 font-mono text-slate-600">{agent ?? "supervisor"}</td>
                      <td className="py-2 font-mono text-[11px] text-slate-500">
                        {Object.keys(rest).length > 0 ? JSON.stringify(rest) : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

function MetricBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
      <div className="text-[11px] font-medium text-slate-500">{label}</div>
      <div className="mt-1 text-xl font-bold text-slate-900">{value}</div>
    </div>
  );
}
