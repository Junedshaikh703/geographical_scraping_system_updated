import type { ClaimKind, RunStatus, StageStatus, VerificationStatus } from "../types";

export function RunStatusBadge({ status }: { status: RunStatus }) {
  const styles: Record<RunStatus, string> = {
    RUNNING: "bg-sky-50 text-sky-700 border-sky-200",
    AWAITING_BDA: "bg-amber-50 text-amber-800 border-amber-200",
    APPROVED_BY_BDA: "bg-emerald-50 text-emerald-700 border-emerald-200",
    REJECTED_BY_BDA: "bg-rose-50 text-rose-700 border-rose-200",
    NEEDS_HUMAN_REVIEW: "bg-orange-50 text-orange-800 border-orange-200",
    FAILED: "bg-red-50 text-red-700 border-red-200",
  };
  const labels: Record<RunStatus, string> = {
    RUNNING: "Running",
    AWAITING_BDA: "Awaiting BDA",
    APPROVED_BY_BDA: "Approved by BDA",
    REJECTED_BY_BDA: "Rejected by BDA",
    NEEDS_HUMAN_REVIEW: "Needs Human Review",
    FAILED: "Failed",
  };
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${styles[status]}`}>
      <span
        className={`h-1.5 w-1.5 rounded-full ${
          status === "APPROVED_BY_BDA"
            ? "bg-emerald-500"
            : status === "AWAITING_BDA"
              ? "bg-amber-500"
              : status === "RUNNING"
                ? "bg-sky-500 animate-pulse"
                : "bg-rose-500"
        }`}
      />
      {labels[status]}
    </span>
  );
}

export function StageStatusBadge({ status }: { status: StageStatus }) {
  const styles: Record<StageStatus, string> = {
    PENDING: "bg-slate-100 text-slate-600 border-slate-200",
    IN_PROGRESS: "bg-sky-50 text-sky-700 border-sky-200",
    APPROVED: "bg-emerald-50 text-emerald-700 border-emerald-200",
    FAILED: "bg-red-50 text-red-700 border-red-200",
    NEEDS_HUMAN_REVIEW: "bg-orange-50 text-orange-800 border-orange-200",
  };
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${styles[status]}`}>
      {status}
    </span>
  );
}

export function ClaimKindBadge({ kind }: { kind: ClaimKind }) {
  const styles: Record<ClaimKind, string> = {
    FACT: "bg-blue-50 text-blue-700 border-blue-200",
    INFERENCE: "bg-violet-50 text-violet-700 border-violet-200",
    UNKNOWN: "bg-slate-100 text-slate-600 border-slate-200",
  };
  return (
    <span className={`inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${styles[kind]}`}>
      {kind}
    </span>
  );
}

export function VerificationBadge({ status }: { status: VerificationStatus }) {
  const styles: Record<VerificationStatus, string> = {
    CONFIRMED: "bg-emerald-50 text-emerald-700 border-emerald-200",
    SINGLE_SOURCE_OFFICIAL: "bg-sky-50 text-sky-700 border-sky-200",
    SINGLE_SOURCE_PRESS: "bg-indigo-50 text-indigo-700 border-indigo-200",
    CONFLICTING: "bg-rose-50 text-rose-700 border-rose-200",
    POSSIBLY_OUTDATED: "bg-amber-50 text-amber-800 border-amber-200",
    INFERRED: "bg-violet-50 text-violet-700 border-violet-200",
    UNVERIFIED: "bg-slate-100 text-slate-600 border-slate-200",
  };
  return (
    <span className={`inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium ${styles[status]}`}>
      {status}
    </span>
  );
}

export function FitBadge({ fit }: { fit: "STRONG" | "MODERATE" | "WEAK" }) {
  const styles = {
    STRONG: "bg-emerald-50 text-emerald-700 border-emerald-200",
    MODERATE: "bg-amber-50 text-amber-800 border-amber-200",
    WEAK: "bg-slate-100 text-slate-600 border-slate-200",
  };
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${styles[fit]}`}>
      {fit} FIT
    </span>
  );
}

export function RelevanceBadge({ relevance }: { relevance: "HIGH" | "MEDIUM" | "LOW" }) {
  const styles = {
    HIGH: "bg-emerald-50 text-emerald-700 border-emerald-200",
    MEDIUM: "bg-amber-50 text-amber-800 border-amber-200",
    LOW: "bg-slate-100 text-slate-600 border-slate-200",
  };
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${styles[relevance]}`}>
      {relevance} RELEVANCE
    </span>
  );
}
