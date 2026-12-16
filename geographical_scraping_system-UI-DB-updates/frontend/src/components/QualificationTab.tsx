import { AlertCircle, HelpCircle, Lightbulb, Target } from "lucide-react";
import { getStageOutput, type QualificationOutput, type ResearchOutput, type WorkflowDetail } from "../types";
import { FitBadge } from "./StatusBadge";

export function QualificationTab({ run }: { run: WorkflowDetail }) {
  const qual = getStageOutput<QualificationOutput>(run, "qualification");
  const research = getStageOutput<ResearchOutput>(run, "research");
  const opportunities = research?.opportunities ?? [];
  const painPoints = research?.pain_points ?? [];

  if (!qual && opportunities.length === 0) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        Qualification and opportunity outputs are not yet available for this run.
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {qual && (
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
            <div>
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-indigo-600">
                <Target className="h-4 w-4" />
                ICP Qualification Rubric
              </div>
              <h3 className="mt-1 text-base font-semibold text-slate-900">{qual.icp_name}</h3>
            </div>
            <div className="text-right">
              <div className="text-2xl font-bold text-slate-900">{qual.total_score.toFixed(1)} / 100</div>
              <div className="font-mono text-xs font-semibold text-indigo-700">{qual.tier}</div>
            </div>
          </div>

          <div className="mt-4 rounded-lg border border-indigo-100 bg-indigo-50/50 p-3.5 text-xs leading-relaxed text-indigo-950">
            <span className="font-semibold">Demand vs. Capability Note: </span>
            {qual.demand_vs_capability_note}
          </div>

          <div className="mt-5 space-y-4">
            {qual.criteria.map((c) => {
              const pct = (c.score / 5) * 100;
              const contribution = (c.weight * c.score) / 5;
              return (
                <div key={c.name} className="rounded-lg border border-slate-200 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-semibold text-slate-900">{c.name}</span>
                      {c.status && (
                        <span
                          className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                            c.status === "MET"
                              ? "bg-emerald-100 text-emerald-800"
                              : c.status === "PARTIAL"
                                ? "bg-amber-100 text-amber-800"
                                : c.status === "UNMET"
                                  ? "bg-rose-100 text-rose-800"
                                  : "bg-slate-100 text-slate-600"
                          }`}
                        >
                          {c.status}
                        </span>
                      )}
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                        Weight {c.weight}%
                      </span>
                    </div>
                    <div className="text-xs font-semibold text-slate-800">
                      {c.score} / 5 <span className="text-slate-400">({contribution.toFixed(1)} / {c.weight} pts)</span>
                    </div>
                  </div>
                  <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className={`h-full rounded-full ${
                        c.score >= 4 ? "bg-emerald-500" : c.score >= 2.5 ? "bg-amber-500" : "bg-rose-500"
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <p className="mt-2.5 text-xs leading-relaxed text-slate-700">{c.rationale}</p>
                  {c.basis_claim_ids.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {c.basis_claim_ids.map((cid) => (
                        <span
                          key={cid}
                          className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-600"
                        >
                          {cid}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          <div className="mt-5 grid gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-rose-200 bg-rose-50/40 p-4">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-rose-900">
                <AlertCircle className="h-3.5 w-3.5" />
                Fit Gaps
              </div>
              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-rose-900">
                {qual.fit_gaps.map((g, i) => (
                  <li key={i}>{g}</li>
                ))}
              </ul>
            </div>

            <div className="rounded-lg border border-amber-200 bg-amber-50/40 p-4">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-900">
                <HelpCircle className="h-3.5 w-3.5" />
                Uncertainties
              </div>
              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-amber-900">
                {qual.uncertainties.map((u, i) => (
                  <li key={i}>{u}</li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}

      {/* Inferred Opportunities & Pain Points */}
      {(opportunities.length > 0 || painPoints.length > 0) && (
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Lightbulb className="h-4 w-4 text-violet-600" />
            Inferred Opportunities & Pain Points
          </div>
          <p className="mt-1 text-xs text-slate-500">
            All items below are <span className="font-mono font-semibold text-violet-700">INFERENCE</span> signals mapped from cited FACT claims — never presented as direct demand.
          </p>

          <div className="mt-4 grid gap-4 md:grid-cols-2">
            {opportunities.map((opp) => (
              <div key={opp.id} className="flex flex-col justify-between rounded-lg border border-slate-200 p-4">
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-slate-500">{opp.id}</span>
                    <FitBadge fit={opp.fit} />
                  </div>
                  <h4 className="mt-1.5 text-sm font-semibold text-slate-900">{opp.title}</h4>
                  <div className="mt-1 inline-block rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                    {opp.icp_capability}
                  </div>
                  <p className="mt-2.5 text-xs leading-relaxed text-slate-700">{opp.rationale}</p>
                  <div className="mt-2.5 rounded border border-amber-200/70 bg-amber-50/50 p-2.5 text-[11px] text-amber-950">
                    <span className="font-semibold">Counter-consideration: </span>
                    {opp.counter_considerations}
                  </div>
                </div>
                <div className="mt-3 flex flex-wrap gap-1 border-t border-slate-100 pt-2.5">
                  {opp.basis_claim_ids.map((cid) => (
                    <span
                      key={cid}
                      className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-600"
                    >
                      {cid}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>

          {painPoints.length > 0 && (
            <div className="mt-6 border-t border-slate-100 pt-5">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                Inferred Pain Points
              </h4>
              <div className="mt-3 grid gap-3 md:grid-cols-2">
                {painPoints.map((pp) => (
                  <div key={pp.id} className="rounded-lg border border-slate-200 bg-slate-50/60 p-3.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-slate-500">{pp.id}</span>
                      <FitBadge fit={pp.fit} />
                    </div>
                    <div className="mt-1 font-semibold text-slate-900">{pp.title}</div>
                    <p className="mt-1.5 text-slate-700">{pp.rationale}</p>
                    <p className="mt-1.5 text-[11px] text-slate-500">Caveat: {pp.counter_considerations}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
