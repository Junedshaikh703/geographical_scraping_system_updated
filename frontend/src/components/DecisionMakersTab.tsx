import { AlertTriangle, ExternalLink, Lock, UserX, Users } from "lucide-react";
import { getStageOutput, type DecisionMakerOutput, type WorkflowDetail } from "../types";
import { RelevanceBadge } from "./StatusBadge";

export function DecisionMakersTab({ run }: { run: WorkflowDetail }) {
  const dm = getStageOutput<DecisionMakerOutput>(run, "decision_makers");

  if (!dm) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        Decision-maker discovery output is not available for this run.
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-5 py-4 shadow-xs">
        <div className="flex items-center gap-2.5">
          <Users className="h-4 w-4 text-indigo-600" />
          <div>
            <h3 className="text-sm font-semibold text-slate-900">Identified Decision-Makers</h3>
            <p className="text-xs text-slate-500">
              Verified employment evidence only. Contact details are never fabricated.
            </p>
          </div>
        </div>
        <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-700">
          {dm.people.length} identified
        </span>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        {dm.people.map((person) => (
          <div key={person.name} className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <div>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h4 className="text-base font-semibold text-slate-900">{person.name}</h4>
                  <p className="mt-0.5 text-xs font-medium text-slate-600">{person.title}</p>
                </div>
                <RelevanceBadge relevance={person.relevance} />
              </div>

              {person.title_conflict && (
                <div className="mt-3 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" />
                  <span>
                    <span className="font-semibold">Title conflict across sources:</span> confirm current role before outreach.
                  </span>
                </div>
              )}

              <p className="mt-3 text-xs leading-relaxed text-slate-700">{person.relevance_reason}</p>

              <div className="mt-4 space-y-2">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  Employment Evidence
                </div>
                {person.evidence.map((ev, i) => (
                  <div key={i} className="rounded-lg border border-slate-200 bg-slate-50/70 p-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[11px] font-semibold text-indigo-700">[{ev.source_id}]</span>
                      <a
                        href={ev.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-indigo-600"
                      >
                        Source <ExternalLink className="h-3 w-3" />
                      </a>
                    </div>
                    <blockquote className="mt-1 border-l-2 border-slate-300 pl-2 text-slate-700 italic">
                      "{ev.quote}"
                    </blockquote>
                  </div>
                ))}
              </div>
            </div>

            <div className="mt-4 flex items-center gap-2 border-t border-slate-100 pt-3 text-xs text-slate-500">
              <Lock className="h-3.5 w-3.5 text-slate-400" />
              {person.contact?.email || person.contact?.phone ? (
                <span>
                  {person.contact.email ?? ""} {person.contact.phone ?? ""}
                </span>
              ) : (
                <span>No contact details collected — enrich via authorised tool</span>
              )}
            </div>
          </div>
        ))}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-600">
            <UserX className="h-4 w-4 text-slate-400" />
            Unidentified Target Roles
          </div>
          {dm.unknowns.length > 0 ? (
            <ul className="mt-3 list-disc space-y-1.5 pl-4 text-xs text-slate-700">
              {dm.unknowns.map((u, i) => (
                <li key={i}>{u}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-xs text-slate-500">None listed.</p>
          )}
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-600">
            Rejected Candidates
          </div>
          {dm.rejected_candidates.length > 0 ? (
            <ul className="mt-3 list-disc space-y-1.5 pl-4 text-xs text-slate-700">
              {dm.rejected_candidates.map((rc, i) => (
                <li key={i}>{rc}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-xs text-slate-500">No candidates rejected during discovery.</p>
          )}
        </div>
      </div>
    </div>
  );
}
