import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertOctagon,
  AlertTriangle,
  Check,
  Copy,
  Download,
  FileText,
  Lock,
  ShieldAlert,
  UserCheck,
} from "lucide-react";
import {
  getStageOutput,
  type QualificationOutput,
  type ReportResponse,
  type RunMetrics,
  type VerificationOutput,
  type WorkflowDetail,
} from "../types";

interface ReportOverviewTabProps {
  run: WorkflowDetail;
  report: ReportResponse | null;
  reportError: string | null;
  metrics: RunMetrics | null;
  onOpenBdaGate: () => void;
}

export function ReportOverviewTab({
  run,
  report,
  reportError,
  metrics,
  onOpenBdaGate,
}: ReportOverviewTabProps) {
  const [copied, setCopied] = useState(false);

  const qual = getStageOutput<QualificationOutput>(run, "qualification");
  const ver = getStageOutput<VerificationOutput>(run, "verification");
  const approvedStages = Object.values(run.stages).filter((s) => s.status === "APPROVED").length;
  const totalStages = Object.keys(run.stages).length;
  const conflictsCount = ver?.conflicts?.length ?? 0;

  const handleCopy = async () => {
    if (!report?.markdown) return;
    await navigator.clipboard.writeText(report.markdown);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const handleDownload = () => {
    if (!report?.markdown) return;
    const blob = new Blob([report.markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${run.company.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${run.run_id}-report.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-5">
      {/* KPI summary cards */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">ICP Qualification Score</div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">
              {qual ? `${qual.total_score.toFixed(1)}` : "—"}
            </span>
            <span className="text-xs text-slate-400">/ 100</span>
          </div>
          <div className="mt-1 truncate font-mono text-[11px] font-medium text-indigo-700">
            {qual?.tier ?? "Not qualified"}
            {run.priority_band ? ` · ${run.priority_band} (${run.unified_priority_score?.toFixed(0) ?? "—"})` : ""}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">Pipeline Stages Passed</div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">{approvedStages}</span>
            <span className="text-xs text-slate-400">/ {totalStages} stages</span>
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {metrics ? `First-pass approval: ${Math.round((metrics.first_pass_approval_rate ?? 0) * 100)}%` : "Review-gated"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">Verified Fact Claims</div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">
              {metrics?.source_coverage.fact_claims_with_verified_quote ?? "—"}
            </span>
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {metrics
              ? `2+ source corroboration: ${metrics.source_coverage.claims_corroborated_by_2plus_sources}`
              : "Quote-entailed"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">Conflicts & Warnings</div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className={`text-2xl font-bold ${conflictsCount > 0 ? "text-amber-700" : "text-slate-900"}`}>
              {conflictsCount}
            </span>
            <span className="text-xs text-slate-400">source conflicts</span>
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {run.open_issues.length} open issue{run.open_issues.length === 1 ? "" : "s"}
          </div>
        </div>
      </div>

      {/* BDA Action Callout */}
      {run.status === "AWAITING_BDA" && (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-amber-300 bg-amber-50/80 px-5 py-4">
          <div className="flex items-start gap-3">
            <UserCheck className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
            <div>
              <div className="text-sm font-semibold text-amber-950">
                Final Action Review Passed — Awaiting Your BDA Decision
              </div>
              <p className="mt-0.5 text-xs text-amber-800">
                Review the cited report below, verify unresolved conflicts and next steps, then approve, request modifications, or reject in the BDA Gate.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onOpenBdaGate}
            className="rounded-lg bg-amber-600 px-3.5 py-2 text-xs font-semibold text-white shadow-2xs hover:bg-amber-700"
          >
            Open BDA Decision Gate
          </button>
        </div>
      )}

      {/* Open Issues / Warnings */}
      {run.open_issues.length > 0 && (
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            {run.status === "NEEDS_HUMAN_REVIEW" || run.status === "FAILED"
              ? "Blocking Issues Halting Pipeline"
              : "Final Review Warnings & Caveats"}
          </div>
          <div className="mt-3 space-y-2">
            {run.open_issues.map((issue, idx) => (
              <div
                key={`${issue.code}-${idx}`}
                className={`flex items-start gap-2.5 rounded-lg border px-3 py-2 text-xs ${
                  issue.severity === "critical"
                    ? "border-rose-200 bg-rose-50 text-rose-900"
                    : issue.severity === "major"
                      ? "border-orange-200 bg-orange-50 text-orange-900"
                      : "border-amber-200 bg-amber-50/70 text-amber-900"
                }`}
              >
                <span className="mt-0.5 shrink-0 rounded bg-white/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase">
                  {issue.severity}
                </span>
                <div>
                  <span className="font-mono font-semibold">{issue.code}</span>: {issue.message}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Report Content or Blocked Notice */}
      {report ? (
        <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-6 py-4">
            <div className="flex items-center gap-2.5">
              <FileText className="h-4 w-4 text-indigo-600" />
              <span className="text-sm font-semibold text-slate-900">Cited Discovery Report</span>
              {run.status !== "APPROVED_BY_BDA" && (
                <span className="inline-flex items-center gap-1 rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                  <Lock className="h-3 w-3" />
                  Draft pending BDA approval
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleCopy}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? "Copied" : "Copy Markdown"}
              </button>
              <button
                type="button"
                onClick={handleDownload}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <Download className="h-3.5 w-3.5" />
                Export .md
              </button>
            </div>
          </div>

          <div className="cde-markdown overflow-x-auto px-6 py-6">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{report.markdown}</ReactMarkdown>
          </div>
        </div>
      ) : (
        <div className="rounded-xl border border-rose-200 bg-rose-50/70 p-6">
          <div className="flex items-start gap-3">
            {run.status === "FAILED" ? (
              <AlertOctagon className="mt-0.5 h-5 w-5 text-rose-600" />
            ) : (
              <ShieldAlert className="mt-0.5 h-5 w-5 text-orange-600" />
            )}
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Report Withheld by Supervisor Gate ({run.status})
              </h3>
              <p className="mt-1 text-xs text-slate-700">
                {reportError ??
                  "The discovery report is only released after all 6 stages and Final Action Review pass."}
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
