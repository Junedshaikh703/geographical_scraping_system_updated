import { useMemo, useState } from "react";
import { AlertTriangle, BookOpen, ExternalLink, Search, ShieldCheck } from "lucide-react";
import {
  getStageOutput,
  type Claim,
  type DiscoveryOutput,
  type EvidenceDoc,
  type ResearchOutput,
  type VerificationOutput,
  type VerifiedItem,
  type WorkflowDetail,
} from "../types";
import { ClaimKindBadge, VerificationBadge } from "./StatusBadge";

interface ClaimsEvidenceTabProps {
  run: WorkflowDetail;
  evidenceDocs: EvidenceDoc[];
}

export function ClaimsEvidenceTab({ run, evidenceDocs }: ClaimsEvidenceTabProps) {
  const [subView, setSubView] = useState<"claims" | "conflicts" | "corpus">("claims");
  const [query, setQuery] = useState("");
  const [kindFilter, setKindFilter] = useState<"ALL" | "FACT" | "INFERENCE" | "UNKNOWN">("ALL");
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(
    evidenceDocs[0]?.source_id ?? null,
  );

  const disc = getStageOutput<DiscoveryOutput>(run, "discovery");
  const res = getStageOutput<ResearchOutput>(run, "research");
  const ver = getStageOutput<VerificationOutput>(run, "verification");

  const verificationMap = useMemo(() => {
    const map = new Map<string, VerifiedItem>();
    for (const item of ver?.items ?? []) {
      map.set(item.claim_id, item);
    }
    return map;
  }, [ver]);

  const allClaims = useMemo(() => {
    const byId = new Map<string, { claim: Claim; stages: string[] }>();
    const add = (claims: Claim[] | undefined, stage: string) => {
      for (const c of claims ?? []) {
        const existing = byId.get(c.id);
        if (existing) {
          if (!existing.stages.includes(stage)) existing.stages.push(stage);
        } else {
          byId.set(c.id, { claim: c, stages: [stage] });
        }
      }
    };
    add(disc?.claims, "discovery");
    add(res?.claims, "research");
    return Array.from(byId.values());
  }, [disc, res]);

  const filteredClaims = useMemo(() => {
    const q = query.trim().toLowerCase();
    return allClaims.filter(({ claim }) => {
      if (kindFilter !== "ALL" && claim.kind !== kindFilter) return false;
      if (!q) return true;
      return (
        claim.id.toLowerCase().includes(q) ||
        claim.topic.toLowerCase().includes(q) ||
        claim.text.toLowerCase().includes(q)
      );
    });
  }, [allClaims, kindFilter, query]);

  const conflicts = ver?.conflicts ?? [];
  const activeDoc =
    evidenceDocs.find((d) => d.source_id === selectedSourceId) ?? evidenceDocs[0] ?? null;

  const jumpToSource = (sourceId: string) => {
    setSelectedSourceId(sourceId);
    setSubView("corpus");
  };

  return (
    <div className="space-y-5">
      {/* Sub-navigation */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => setSubView("claims")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              subView === "claims"
                ? "bg-indigo-600 text-white"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            Verified Claims ({allClaims.length})
          </button>
          <button
            type="button"
            onClick={() => setSubView("conflicts")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              subView === "conflicts"
                ? "bg-indigo-600 text-white"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <AlertTriangle className="h-3.5 w-3.5" />
            Source Conflicts ({conflicts.length})
          </button>
          <button
            type="button"
            onClick={() => setSubView("corpus")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              subView === "corpus"
                ? "bg-indigo-600 text-white"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <BookOpen className="h-3.5 w-3.5" />
            Evidence Corpus ({evidenceDocs.length})
          </button>
        </div>

        {ver?.critical_checks && Object.keys(ver.critical_checks).length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {Object.entries(ver.critical_checks).map(([attr, status]) => (
              <span
                key={attr}
                className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[10px] text-slate-600"
              >
                {attr}: <strong className="text-slate-800">{status}</strong>
              </span>
            ))}
          </div>
        )}
      </div>

      {subView === "claims" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative flex-1 min-w-[220px]">
              <Search className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-slate-400" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter claims by ID, topic, or text..."
                className="w-full rounded-lg border border-slate-300 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
              />
            </div>
            <div className="flex gap-1 rounded-lg border border-slate-200 bg-white p-1">
              {(["ALL", "FACT", "INFERENCE", "UNKNOWN"] as const).map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setKindFilter(k)}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-semibold ${
                    kindFilter === k ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  {k}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-3">
            {filteredClaims.map(({ claim, stages }) => {
              const vItem = verificationMap.get(claim.id);
              return (
                <div
                  key={claim.id}
                  className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-slate-800">{claim.id}</span>
                      <ClaimKindBadge kind={claim.kind} />
                      {vItem && <VerificationBadge status={vItem.status} />}
                      <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[10px] text-slate-600">
                        {claim.topic}
                      </span>
                      <span className="text-[11px] text-slate-400">{stages.join(" + ")}</span>
                    </div>
                    {vItem && (
                      <div className="font-mono text-[11px] text-slate-600">
                        Confidence: <strong>{Math.round(vItem.confidence * 100)}%</strong>
                        {vItem.corroborating_sources.length > 0 && (
                          <span className="ml-2 text-slate-400">
                            ({vItem.corroborating_sources.join(", ")})
                          </span>
                        )}
                      </div>
                    )}
                  </div>

                  <p className="mt-2 text-sm text-slate-800">{claim.text}</p>

                  {claim.evidence.length > 0 && (
                    <div className="mt-3 space-y-1.5">
                      {claim.evidence.map((ev, i) => (
                        <div
                          key={i}
                          className="flex flex-wrap items-start justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2 text-xs"
                        >
                          <div className="flex-1">
                            <button
                              type="button"
                              onClick={() => jumpToSource(ev.source_id)}
                              className="mr-2 inline-flex items-center rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100"
                            >
                              {ev.source_id}
                            </button>
                            <span className="text-slate-600 italic">"{ev.quote}"</span>
                          </div>
                          <a
                            href={ev.url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex shrink-0 items-center gap-1 text-[11px] text-slate-500 hover:text-indigo-600"
                          >
                            Link <ExternalLink className="h-3 w-3" />
                          </a>
                        </div>
                      ))}
                    </div>
                  )}

                  {vItem?.note && (
                    <p className="mt-2 text-[11px] text-slate-500">Verification note: {vItem.note}</p>
                  )}
                </div>
              );
            })}
            {filteredClaims.length === 0 && (
              <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-xs text-slate-500">
                No claims match your current filter.
              </div>
            )}
          </div>
        </div>
      )}

      {subView === "conflicts" && (
        <div className="space-y-4">
          {conflicts.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
              No unresolved source conflicts detected.
            </div>
          ) : (
            conflicts.map((conf, idx) => (
              <div
                key={`${conf.attribute}-${idx}`}
                className="rounded-xl border border-amber-300 bg-white p-5 shadow-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <AlertTriangle className="h-4 w-4 text-amber-600" />
                    <span className="font-mono text-sm font-semibold text-slate-900">{conf.attribute}</span>
                    <span className="rounded bg-amber-100 px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-900">
                      {conf.kind}
                    </span>
                  </div>
                  <span className="rounded border border-rose-200 bg-rose-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-rose-700">
                    {conf.resolution}
                  </span>
                </div>
                <p className="mt-2 text-xs text-slate-700">{conf.note}</p>
                <div className="mt-3 grid gap-3 md:grid-cols-2">
                  {conf.values.map((val, vIdx) => (
                    <div key={vIdx} className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs">
                      <div className="flex items-center justify-between">
                        <button
                          type="button"
                          onClick={() => jumpToSource(val.source_id)}
                          className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100"
                        >
                          {val.source_id}
                        </button>
                        <a
                          href={val.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-indigo-600"
                        >
                          Source <ExternalLink className="h-3 w-3" />
                        </a>
                      </div>
                      <div className="mt-1.5 font-semibold text-slate-900">{val.value}</div>
                      <blockquote className="mt-1 border-l-2 border-slate-300 pl-2 text-slate-600 italic">
                        "{val.quote}"
                      </blockquote>
                    </div>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {subView === "corpus" && (
        <div className="grid gap-4 lg:grid-cols-12">
          <div className="space-y-2 lg:col-span-4">
            {evidenceDocs.map((doc) => {
              const active = activeDoc?.source_id === doc.source_id;
              return (
                <button
                  key={doc.source_id}
                  type="button"
                  onClick={() => setSelectedSourceId(doc.source_id)}
                  className={`w-full rounded-xl border p-3.5 text-left transition ${
                    active
                      ? "border-indigo-500 bg-indigo-50/60 ring-2 ring-indigo-500/20"
                      : "border-slate-200 bg-white hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-bold text-indigo-700">{doc.source_id}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                        doc.source_type === "OFFICIAL"
                          ? "bg-emerald-50 text-emerald-700"
                          : "bg-slate-100 text-slate-600"
                      }`}
                    >
                      {doc.source_type}
                    </span>
                  </div>
                  <div className="mt-1 line-clamp-2 text-xs font-semibold text-slate-900">{doc.title}</div>
                  <div className="mt-1 text-[11px] text-slate-500">{doc.publisher}</div>
                </button>
              );
            })}
            {evidenceDocs.length === 0 && (
              <div className="rounded-xl border border-slate-200 bg-white p-6 text-center text-xs text-slate-500">
                No evidence documents loaded for this run.
              </div>
            )}
          </div>

          <div className="lg:col-span-8">
            {activeDoc ? (
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-bold text-indigo-700">
                        [{activeDoc.source_id}]
                      </span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[10px] font-semibold text-slate-700">
                        {activeDoc.source_type}
                      </span>
                      <span className="text-xs text-slate-500">{activeDoc.publisher}</span>
                    </div>
                    <h4 className="mt-1.5 text-base font-semibold text-slate-900">{activeDoc.title}</h4>
                  </div>
                  <a
                    href={activeDoc.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-indigo-600 hover:bg-slate-50"
                  >
                    Open URL <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                </div>

                <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-slate-500">
                  <span>
                    Retrieved: <strong>{new Date(activeDoc.retrieved_at).toLocaleString()}</strong>
                  </span>
                  <span>
                    Published: <strong>{activeDoc.published_date ?? "Not stated"}</strong>
                  </span>
                  <span>
                    Method: <strong>{activeDoc.retrieval_method}</strong>
                  </span>
                </div>

                {activeDoc.fidelity_note && (
                  <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
                    <span className="font-semibold">Fidelity note:</span> {activeDoc.fidelity_note}
                  </div>
                )}

                <pre className="mt-4 max-h-[520px] overflow-y-auto whitespace-pre-wrap rounded-lg border border-slate-200 bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-100">
                  {activeDoc.text}
                </pre>
              </div>
            ) : (
              <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-xs text-slate-500">
                Select a document to inspect its retrieved content.
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
