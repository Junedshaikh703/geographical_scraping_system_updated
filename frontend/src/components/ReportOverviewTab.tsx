import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertOctagon,
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  FileText,
  Mail,
  Send,
  ShieldAlert,
} from "lucide-react";
import {
  getStageOutput,
  type DecisionMakerOutput,
  type DiscoveryOutput,
  type QualificationOutput,
  type ReportResponse,
  type ResearchOutput,
  type RunMetrics,
  type VerificationOutput,
  type WorkflowDetail,
} from "../types";

interface ReportOverviewTabProps {
  run: WorkflowDetail;
  report: ReportResponse | null;
  reportError: string | null;
  metrics: RunMetrics | null;
  syncingCrm: boolean;
  crmMessage: { ok: boolean; text: string } | null;
  onSyncCrm: () => Promise<void>;
}

export function ReportOverviewTab({
  run,
  report,
  reportError,
  metrics,
  syncingCrm,
  crmMessage,
  onSyncCrm,
}: ReportOverviewTabProps) {
  const [copied, setCopied] = useState(false);

  const disc = getStageOutput<DiscoveryOutput>(run, "discovery");
  const res = getStageOutput<ResearchOutput>(run, "research");
  const dm = getStageOutput<DecisionMakerOutput>(run, "decision_makers");
  const qual = getStageOutput<QualificationOutput>(run, "qualification");
  const ver = getStageOutput<VerificationOutput>(run, "verification");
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

  const lastCrmSync = run.executed_actions?.length
    ? run.executed_actions[run.executed_actions.length - 1]
    : null;

  return (
    <div className="space-y-5">
      {/* Practical Sales Summary Cards */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">ICP Fit Score</div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">
              {qual ? `${qual.total_score.toFixed(0)}` : "—"}
            </span>
            <span className="text-xs text-slate-400">/ 100</span>
          </div>
          <div className="mt-1 truncate font-mono text-[11px] font-medium text-indigo-700">
            {qual?.tier ?? "Incomplete run"}
            {run.priority_band && run.priority_band !== "UNRESEARCHED"
              ? ` · ${run.priority_band}`
              : ""}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">Industry &amp; Offerings</div>
          <div className="mt-1.5 truncate text-sm font-bold text-slate-900">
            {disc?.industry || run.industry || "General B2B"}
          </div>
          <div className="mt-1 truncate text-xs text-slate-500">
            {disc?.products?.length
              ? disc.products.slice(0, 3).join(", ")
              : "See details below"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">Decision Makers</div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">{dm?.people?.length ?? 0}</span>
            <span className="text-xs text-slate-400">identified</span>
          </div>
          <div className="mt-1 truncate text-xs text-slate-500">
            {dm?.people?.[0] ? dm.people[0].name : "None published on crawled pages"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="text-xs font-medium text-slate-500">Evidence &amp; Conflicts</div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">
              {metrics?.source_coverage.fact_claims_with_verified_quote ??
                (disc?.claims?.length ?? 0) + (res?.claims?.length ?? 0)}
            </span>
            <span className="text-xs text-slate-400">cited facts</span>
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {conflictsCount === 0
              ? "No source conflicts"
              : `${conflictsCount} source conflict(s) flagged`}
          </div>
        </div>
      </div>

      {/* CRM Sync Feedback */}
      {crmMessage && (
        <div
          className={`flex items-center gap-2 rounded-xl border px-4 py-3 text-xs ${
            crmMessage.ok
              ? "border-emerald-200 bg-emerald-50 text-emerald-900"
              : "border-rose-200 bg-rose-50 text-rose-800"
          }`}
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{crmMessage.text}</span>
        </div>
      )}

      {/* Failure Issues (only shown when failed) */}
      {run.status === "FAILED" && run.open_issues.length > 0 && (
        <div className="rounded-xl border border-rose-200 bg-rose-50/60 p-4 shadow-xs">
          <div className="flex items-center gap-2 text-xs font-semibold text-rose-950">
            <AlertTriangle className="h-4 w-4 text-rose-600" />
            Discovery run failed — click &ldquo;Re-run Fresh&rdquo; above to retry
          </div>
          <div className="mt-2 space-y-1.5">
            {run.open_issues.map((issue, idx) => (
              <div key={`${issue.code}-${idx}`} className="text-xs text-rose-900">
                <span className="font-mono font-semibold">{issue.code}</span>: {issue.message}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Report Content OR Partial Findings Preview */}
      {report ? (
        <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-6 py-3.5">
            <div className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-indigo-600" />
              <span className="text-sm font-semibold text-slate-900">Prospect Research Report</span>
              {lastCrmSync && (
                <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                  Last synced {new Date(lastCrmSync.executed_at).toLocaleTimeString()}
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <a
                href={`/?section=outreach&company_id=${encodeURIComponent(run.company_id || "")}&city=${encodeURIComponent(run.city || "")}&company=${encodeURIComponent(run.company || "")}`}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white shadow-xs hover:bg-indigo-700"
              >
                <Mail className="h-3.5 w-3.5" />
                Email Outreach
              </a>
              <button
                type="button"
                disabled={syncingCrm || run.status !== "COMPLETED"}
                onClick={() => void onSyncCrm()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white shadow-xs hover:bg-emerald-700 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                {syncingCrm ? "Syncing..." : "Sync to CRM"}
              </button>
              <button
                type="button"
                onClick={handleCopy}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? "Copied" : "Copy"}
              </button>
              <button
                type="button"
                onClick={handleDownload}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <Download className="h-3.5 w-3.5" />
                Download .md
              </button>
            </div>
          </div>

          <div className="cde-markdown overflow-x-auto px-6 py-6">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{report.markdown}</ReactMarkdown>
          </div>
        </div>
      ) : (
        <div className="space-y-4">
          {disc && (
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <h3 className="text-sm font-semibold text-slate-900">Collected Company Summary (Partial)</h3>
              <p className="mt-1.5 text-xs text-slate-600">{disc.business_model}</p>
              {disc.products.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {disc.products.map((p) => (
                    <span
                      key={p}
                      className="rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-700"
                    >
                      {p}
                    </span>
                  ))}
                </div>
              )}
              {res?.opportunities && res.opportunities.length > 0 && (
                <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
                  <div className="text-xs font-semibold text-slate-700">Identified Opportunities</div>
                  {res.opportunities.map((o) => (
                    <div key={o.id} className="rounded-lg bg-slate-50 p-2.5 text-xs text-slate-700">
                      <strong>{o.title}:</strong> {o.rationale}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-5">
            <div className="flex items-start gap-3">
              {run.status === "FAILED" ? (
                <AlertOctagon className="mt-0.5 h-5 w-5 text-rose-600" />
              ) : (
                <ShieldAlert className="mt-0.5 h-5 w-5 text-sky-600" />
              )}
              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  Full report not generated yet ({run.status})
                </h3>
                <p className="mt-1 text-xs text-slate-600">
                  {reportError ?? "Click 'Re-run Fresh' above to complete all stages and generate the full report."}
                </p>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
