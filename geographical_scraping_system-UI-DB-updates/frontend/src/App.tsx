import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  ArrowLeft,
  Compass,
  ExternalLink,
  FileText,
  Plus,
  RefreshCw,
  ShieldCheck,
  Target,
  UserCheck,
  Users,
} from "lucide-react";
import { api } from "./api";
import { BdaGateTab } from "./components/BdaGateTab";
import { ClaimsEvidenceTab } from "./components/ClaimsEvidenceTab";
import { DecisionMakersTab } from "./components/DecisionMakersTab";
import { NewRunPanel } from "./components/NewRunPanel";
import { PipelineStepper } from "./components/PipelineStepper";
import { QualificationTab } from "./components/QualificationTab";
import { ReportOverviewTab } from "./components/ReportOverviewTab";
import { RunStatusBadge } from "./components/StatusBadge";
import { TraceStagesTab } from "./components/TraceStagesTab";
import type {
  EvidenceDoc,
  HealthResponse,
  ICPInfo,
  ReportResponse,
  RunMetrics,
  RunSummary,
  TraceEvent,
  WorkflowDetail,
} from "./types";

type ActiveTab = "overview" | "bda" | "qualification" | "decision_makers" | "evidence" | "trace";

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [icp, setIcp] = useState<ICPInfo | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [showLauncher, setShowLauncher] = useState(false);

  const [runDetail, setRunDetail] = useState<WorkflowDetail | null>(null);
  const [report, setReport] = useState<ReportResponse | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);
  const [evidenceDocs, setEvidenceDocs] = useState<EvidenceDoc[]>([]);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [metrics, setMetrics] = useState<RunMetrics | null>(null);

  const [activeTab, setActiveTab] = useState<ActiveTab>("overview");
  const [selectedStage, setSelectedStage] = useState<string>("discovery");
  const [loadingRun, setLoadingRun] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [submittingBda, setSubmittingBda] = useState(false);
  const [bdaError, setBdaError] = useState<string | null>(null);
  const [globalError, setGlobalError] = useState<string | null>(null);

  const loadRunBundle = useCallback(async (runId: string) => {
    setLoadingRun(true);
    setGlobalError(null);
    setReportError(null);
    try {
      const [detailData, evidenceData, traceData] = await Promise.all([
        api.getRunDetail(runId),
        api.getEvidence(runId),
        api.getTrace(runId),
      ]);
      setRunDetail(detailData);
      setEvidenceDocs(evidenceData.docs);
      setTrace(traceData);

      try {
        const rep = await api.getReport(runId);
        setReport(rep);
      } catch (err) {
        setReport(null);
        setReportError(err instanceof Error ? err.message : "Report unavailable");
      }

      try {
        const m = await api.getMetrics(runId);
        setMetrics(m);
      } catch {
        setMetrics(null);
      }
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "Failed to load run details");
    } finally {
      setLoadingRun(false);
    }
  }, []);

  const refreshAll = useCallback(async () => {
    try {
      const [h, icpData, runList] = await Promise.all([api.health(), api.icp(), api.listRuns()]);
      setHealth(h);
      setIcp(icpData);
      setRuns(runList);
      const urlRunId = new URLSearchParams(window.location.search).get("run_id");
      if (urlRunId && runList.some((r) => r.run_id === urlRunId) && !selectedRunId) {
        setSelectedRunId(urlRunId);
      } else if (runList.length > 0 && !selectedRunId && !showLauncher) {
        setSelectedRunId(runList[0].run_id);
      } else if (runList.length === 0) {
        setShowLauncher(true);
      }
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "Unable to connect to CDE API");
    }
  }, [selectedRunId, showLauncher]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    if (selectedRunId && !showLauncher) {
      void loadRunBundle(selectedRunId);
    }
  }, [selectedRunId, showLauncher, loadRunBundle]);

  useEffect(() => {
    if (!selectedRunId || showLauncher || runDetail?.status !== "RUNNING") return;
    const id = window.setInterval(() => {
      void loadRunBundle(selectedRunId);
      void api.listRuns().then(setRuns).catch(() => undefined);
    }, 2000);
    return () => window.clearInterval(id);
  }, [selectedRunId, showLauncher, runDetail?.status, loadRunBundle]);

  const handleStartRun = async (payload: {
    company: string;
    website: string;
    instruction: string;
    company_id?: string;
    city?: string;
    industry?: string;
    research_provider?: string;
    icp_profile?: Record<string, unknown>;
    async_mode?: boolean;
    force_refresh?: boolean;
  }) => {
    setLaunching(true);
    setLaunchError(null);
    try {
      const res = await api.startRun(payload);
      const updatedRuns = await api.listRuns();
      setRuns(updatedRuns);
      setSelectedRunId(res.run_id);
      setShowLauncher(false);
      setActiveTab("overview");
      await loadRunBundle(res.run_id);
    } catch (err) {
      setLaunchError(err instanceof Error ? err.message : "Failed to start discovery run");
    } finally {
      setLaunching(false);
    }
  };

  const handleExecuteAction = async (stepId: string, actor: string) => {
    if (!selectedRunId) return;
    setSubmittingBda(true);
    setBdaError(null);
    try {
      await api.executeAction(selectedRunId, stepId, actor);
      await loadRunBundle(selectedRunId);
    } catch (err) {
      setBdaError(err instanceof Error ? err.message : "Failed to execute ActionGate step");
    } finally {
      setSubmittingBda(false);
    }
  };

  const handleSubmitBda = async (payload: {
    decision: "APPROVE" | "REJECT" | "REQUEST_MODIFICATIONS";
    actor: string;
    comments: string;
    rework_stage: string | null;
    next_step_decisions: Record<string, boolean>;
  }) => {
    if (!selectedRunId) return;
    setSubmittingBda(true);
    setBdaError(null);
    try {
      await api.submitBdaDecision(selectedRunId, payload);
      const updatedRuns = await api.listRuns();
      setRuns(updatedRuns);
      await loadRunBundle(selectedRunId);
    } catch (err) {
      setBdaError(err instanceof Error ? err.message : "Failed to submit BDA decision");
    } finally {
      setSubmittingBda(false);
    }
  };

  const handleSelectStageFromStepper = (stage: string) => {
    setSelectedStage(stage);
    setActiveTab("trace");
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Top Navbar */}
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-xs">
              <Compass className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-tight text-slate-900 sm:text-base">
                Customer Discovery Engine
              </h1>
              <p className="text-[11px] text-slate-500">
                Multi-Agent Research, ICP Qualification &amp; BDA Governance Workbench
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <a
              href="/"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Dakini Scraper
            </a>
            {health && (
              <div className="hidden items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] text-slate-600 md:flex">
                <span className="h-2 w-2 rounded-full bg-emerald-500" />
                <span>
                  Research: <strong className="font-mono text-slate-800">{health.research_provider}</strong>
                </span>
                <span className="text-slate-300">|</span>
                <span>
                  LLM: <strong className="font-mono text-slate-800">{health.llm_provider}</strong>
                </span>
              </div>
            )}

            <button
              type="button"
              onClick={() => void refreshAll()}
              title="Refresh runs"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Refresh</span>
            </button>

            <button
              type="button"
              onClick={() => setShowLauncher(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white shadow-xs hover:bg-indigo-700"
            >
              <Plus className="h-3.5 w-3.5" />
              New Run
            </button>
          </div>
        </div>
      </header>

      <div className="mx-auto grid max-w-[1440px] gap-6 px-4 py-6 sm:px-6 lg:grid-cols-12">
        {/* Left Sidebar: Run History */}
        <aside className="space-y-3 lg:col-span-3">
          <div className="flex items-center justify-between px-1">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Discovery Runs ({runs.length})
            </h2>
          </div>

          <div className="space-y-2">
            {runs.map((r) => {
              const active = !showLauncher && selectedRunId === r.run_id;
              return (
                <button
                  key={r.run_id}
                  type="button"
                  onClick={() => {
                    setSelectedRunId(r.run_id);
                    setShowLauncher(false);
                  }}
                  className={`w-full rounded-xl border p-3.5 text-left transition ${
                    active
                      ? "border-indigo-500 bg-white ring-2 ring-indigo-500/20 shadow-xs"
                      : "border-slate-200 bg-white hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="font-semibold text-sm text-slate-900">{r.company}</div>
                    {r.reported_score !== null && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] font-bold text-slate-800">
                        {r.reported_score.toFixed(0)}
                      </span>
                    )}
                  </div>
                  <div className="mt-1.5">
                    <RunStatusBadge status={r.status} />
                  </div>
                  <div className="mt-2 flex items-center justify-between font-mono text-[10px] text-slate-400">
                    <span>{r.run_id}</span>
                    <span>
                      {r.stages_approved}/{r.total_stages} stages
                    </span>
                  </div>
                </button>
              );
            })}

            {runs.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-5 text-center text-xs text-slate-500">
                No discovery runs yet. Launch your first run to begin.
              </div>
            )}
          </div>
        </aside>

        {/* Main Workspace */}
        <main className="min-w-0 space-y-5 lg:col-span-9">
          {globalError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
              {globalError}
            </div>
          )}

          {showLauncher || !selectedRunId ? (
            <NewRunPanel
              health={health}
              icp={icp}
              submitting={launching}
              error={launchError}
              onStartRun={handleStartRun}
              onCancel={selectedRunId ? () => setShowLauncher(false) : undefined}
            />
          ) : loadingRun && !runDetail ? (
            <div className="rounded-xl border border-slate-200 bg-white p-12 text-center text-sm text-slate-500">
              Loading discovery run <span className="font-mono">{selectedRunId}</span>...
            </div>
          ) : runDetail ? (
            <>
              {/* Run Header */}
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <div className="flex flex-wrap items-center gap-2.5">
                      <h2 className="text-xl font-bold text-slate-900">{runDetail.company}</h2>
                      <RunStatusBadge status={runDetail.status} />
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
                      <a
                        href={runDetail.website}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-indigo-600 hover:underline"
                      >
                        {runDetail.website}
                        <ExternalLink className="h-3 w-3" />
                      </a>
                      <span className="font-mono">Run ID: {runDetail.run_id}</span>
                      <span>Created: {new Date(runDetail.created_at).toLocaleString()}</span>
                    </div>
                    {runDetail.instruction && (
                      <p className="mt-2 rounded-lg bg-slate-50 px-3 py-1.5 text-xs text-slate-600">
                        <span className="font-semibold text-slate-700">Instruction:</span>{" "}
                        {runDetail.instruction}
                      </p>
                    )}
                  </div>
                </div>
              </div>

              {/* Pipeline Stepper */}
              <PipelineStepper
                run={runDetail}
                selectedStage={activeTab === "trace" ? selectedStage : null}
                onSelectStage={handleSelectStageFromStepper}
              />

              {/* Navigation Tabs */}
              <div className="flex flex-wrap gap-1.5 border-b border-slate-200 pb-1">
                <TabButton
                  active={activeTab === "overview"}
                  onClick={() => setActiveTab("overview")}
                  icon={<FileText className="h-3.5 w-3.5" />}
                  label="Overview & Report"
                />
                <TabButton
                  active={activeTab === "bda"}
                  onClick={() => setActiveTab("bda")}
                  icon={<UserCheck className="h-3.5 w-3.5" />}
                  label="BDA Decision Gate"
                  badge={runDetail.status === "AWAITING_BDA" ? "Action" : undefined}
                />
                <TabButton
                  active={activeTab === "qualification"}
                  onClick={() => setActiveTab("qualification")}
                  icon={<Target className="h-3.5 w-3.5" />}
                  label="ICP & Opportunities"
                />
                <TabButton
                  active={activeTab === "decision_makers"}
                  onClick={() => setActiveTab("decision_makers")}
                  icon={<Users className="h-3.5 w-3.5" />}
                  label="Decision Makers"
                />
                <TabButton
                  active={activeTab === "evidence"}
                  onClick={() => setActiveTab("evidence")}
                  icon={<ShieldCheck className="h-3.5 w-3.5" />}
                  label="Claims & Evidence"
                />
                <TabButton
                  active={activeTab === "trace"}
                  onClick={() => setActiveTab("trace")}
                  icon={<Activity className="h-3.5 w-3.5" />}
                  label="Stages & Trace"
                />
              </div>

              {/* Active Tab Body */}
              {activeTab === "overview" && (
                <ReportOverviewTab
                  run={runDetail}
                  report={report}
                  reportError={reportError}
                  metrics={metrics}
                  onOpenBdaGate={() => setActiveTab("bda")}
                />
              )}
              {activeTab === "bda" && (
                <BdaGateTab
                  run={runDetail}
                  submitting={submittingBda}
                  error={bdaError}
                  onSubmitDecision={handleSubmitBda}
                  onExecuteAction={handleExecuteAction}
                />
              )}
              {activeTab === "qualification" && <QualificationTab run={runDetail} />}
              {activeTab === "decision_makers" && <DecisionMakersTab run={runDetail} />}
              {activeTab === "evidence" && (
                <ClaimsEvidenceTab run={runDetail} evidenceDocs={evidenceDocs} />
              )}
              {activeTab === "trace" && (
                <TraceStagesTab
                  run={runDetail}
                  trace={trace}
                  metrics={metrics}
                  selectedStage={selectedStage}
                  onSelectStage={setSelectedStage}
                />
              )}
            </>
          ) : null}
        </main>
      </div>
    </div>
  );
}

function TabButton({
  active,
  onClick,
  icon,
  label,
  badge,
}: {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
  badge?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 rounded-t-lg border-b-2 px-3.5 py-2 text-xs font-semibold transition ${
        active
          ? "border-indigo-600 bg-white text-indigo-700"
          : "border-transparent text-slate-600 hover:bg-slate-100/70 hover:text-slate-900"
      }`}
    >
      {icon}
      <span>{label}</span>
      {badge && (
        <span className="rounded-full bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold text-white">
          {badge}
        </span>
      )}
    </button>
  );
}
