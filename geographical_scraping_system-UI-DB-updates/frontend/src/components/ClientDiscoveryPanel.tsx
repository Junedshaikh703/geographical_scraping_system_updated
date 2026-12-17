import { useCallback, useEffect, useState } from "react";
import {
  Briefcase,
  Building2,
  CheckCircle2,
  Download,
  ExternalLink,
  Globe,
  Loader2,
  Mail,
  MapPin,
  Phone,
  Search,
  Sparkles,
  Trash2,
  User,
} from "lucide-react";
import { api } from "../api";
import type { ClientDiscoverResponse, DakiniCompany, DiscoveredClient, HealthResponse } from "../types";

interface ClientDiscoveryPanelProps {
  health: HealthResponse | null;
  initialCompany?: string;
  initialWebsite?: string;
  initialCompanyId?: string;
  parentCdeRunId?: string;
  embedded?: boolean;
  onOpenCdeRun: (runId: string) => void;
  onRunsUpdated?: () => Promise<void>;
}

const REL_BADGE: Record<string, string> = {
  case_study: "border-indigo-200 bg-indigo-50 text-indigo-700",
  testimonial: "border-emerald-200 bg-emerald-50 text-emerald-700",
  client: "border-sky-200 bg-sky-50 text-sky-700",
  partner: "border-amber-200 bg-amber-50 text-amber-700",
};

const EV_LABEL: Record<string, string> = {
  case_study_text: "Case Study",
  testimonial: "Testimonial",
  client_logo: "Client Logo",
  portfolio_link: "Portfolio Link",
};

export function ClientDiscoveryPanel({
  health,
  initialCompany = "",
  initialWebsite = "",
  initialCompanyId = "",
  parentCdeRunId = "",
  embedded = false,
  onOpenCdeRun,
  onRunsUpdated,
}: ClientDiscoveryPanelProps) {
  const [company, setCompany] = useState(initialCompany);
  const [website, setWebsite] = useState(initialWebsite);
  const [companyId, setCompanyId] = useState(initialCompanyId);
  const [maxPages, setMaxPages] = useState(8);
  const [useLlm, setUseLlm] = useState(true);

  const [scrapedCompanies, setScrapedCompanies] = useState<DakiniCompany[]>([]);
  const [companyFilter, setCompanyFilter] = useState("");

  const [clients, setClients] = useState<DiscoveredClient[]>([]);
  const [searchText, setSearchText] = useState("");
  const [showAllParents, setShowAllParents] = useState(!embedded && !initialWebsite);

  const [discovering, setDiscovering] = useState(false);
  const [lastResult, setLastResult] = useState<ClientDiscoverResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [enrichingId, setEnrichingId] = useState<string | null>(null);
  const [websiteOverrides, setWebsiteOverrides] = useState<Record<string, string>>({});
  const [enrichMessage, setEnrichMessage] = useState<Record<string, { ok: boolean; text: string }>>({});

  useEffect(() => {
    setCompany(initialCompany);
    setWebsite(initialWebsite);
    setCompanyId(initialCompanyId);
    if (initialWebsite) {
      setShowAllParents(false);
    }
  }, [initialCompany, initialWebsite, initialCompanyId]);

  useEffect(() => {
    if (embedded) return;
    void api
      .listCompanies("", "")
      .then(setScrapedCompanies)
      .catch(() => setScrapedCompanies([]));
  }, [embedded]);

  const loadClients = useCallback(async () => {
    try {
      const list = await api.listClients({
        parent_website: showAllParents ? "" : website.trim(),
        search: searchText.trim(),
      });
      setClients(list);
    } catch {
      // non-fatal
    }
  }, [showAllParents, website, searchText]);

  useEffect(() => {
    void loadClients();
  }, [loadClients]);

  const handleDiscover = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!company.trim() || !website.trim()) return;
    setDiscovering(true);
    setError(null);
    try {
      const res = await api.discoverClients({
        company: company.trim(),
        website: website.trim(),
        company_id: companyId.trim(),
        parent_cde_run_id: parentCdeRunId,
        max_pages: maxPages,
        use_llm: useLlm,
      });
      setLastResult(res);
      setShowAllParents(false);
      setClients(res.clients);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Client discovery failed");
    } finally {
      setDiscovering(false);
    }
  };

  const handleEnrich = async (client: DiscoveredClient, runCde: boolean) => {
    setEnrichingId(client.client_id);
    setEnrichMessage((prev) => ({ ...prev, [client.client_id]: { ok: true, text: "" } }));
    try {
      const res = await api.enrichClient(client.client_id, {
        website_override: (websiteOverrides[client.client_id] || "").trim(),
        industry: client.client_industry || "",
        run_cde: runCde,
      });
      if (!res.success) {
        setEnrichMessage((prev) => ({
          ...prev,
          [client.client_id]: { ok: false, text: res.error || "Enrichment failed" },
        }));
      } else {
        setEnrichMessage((prev) => ({
          ...prev,
          [client.client_id]: {
            ok: true,
            text: runCde
              ? "Enriched contacts and completed CDE Deep Discovery!"
              : "Enriched verified contacts and saved to Dakini companies database.",
          },
        }));
        if (res.client) {
          setClients((prev) => prev.map((c) => (c.client_id === client.client_id ? res.client! : c)));
        }
        if (runCde && res.cde_run?.run_id) {
          if (onRunsUpdated) await onRunsUpdated();
          onOpenCdeRun(res.cde_run.run_id);
        }
      }
    } catch (err) {
      setEnrichMessage((prev) => ({
        ...prev,
        [client.client_id]: {
          ok: false,
          text: err instanceof Error ? err.message : "Failed to enrich client",
        },
      }));
    } finally {
      setEnrichingId(null);
    }
  };

  const handleDeleteClient = async (clientId: string) => {
    try {
      await api.deleteClient(clientId);
      setClients((prev) => prev.filter((c) => c.client_id !== clientId));
    } catch {
      // non-fatal
    }
  };

  const handleClearClients = async () => {
    try {
      await api.clearClients(showAllParents ? "" : website.trim());
      setClients([]);
      setLastResult(null);
    } catch {
      // non-fatal
    }
  };

  const filteredScraped = scrapedCompanies
    .filter((c) => {
      if (!companyFilter.trim()) return true;
      const q = companyFilter.toLowerCase();
      return (
        c.company_name.toLowerCase().includes(q) ||
        c.city.toLowerCase().includes(q) ||
        c.website.toLowerCase().includes(q)
      );
    })
    .slice(0, 12);

  return (
    <div className="space-y-5">
      {/* Discovery Form Card */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-indigo-600">
              <Briefcase className="h-3.5 w-3.5" />
              Downstream Client Discovery
            </div>
            <h2 className="mt-1 text-lg font-semibold text-slate-900">
              {embedded ? `Discover Clients of ${company || "Target Company"}` : "Find a Company's Clients & Research Them"}
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Crawls /clients, /portfolio, /case-studies, /testimonials, and client-logo sections to find who this company serves, then lets you enrich their contacts or run full CDE discovery on any client.
            </p>
          </div>
          {clients.length > 0 && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void handleClearClients()}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Clear List
              </button>
              <a
                href={api.clientsExportUrl(showAllParents ? "" : website.trim())}
                download="discovered_clients.csv"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <Download className="h-3.5 w-3.5" />
                Export Clients CSV
              </a>
            </div>
          )}
        </div>

        <form onSubmit={handleDiscover} className="mt-4 space-y-4">
          {!embedded && scrapedCompanies.length > 0 && (
            <div className="rounded-lg border border-indigo-200/70 bg-indigo-50/40 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-indigo-900">
                  <Building2 className="h-3.5 w-3.5 text-indigo-600" />
                  Pick from Dakini Scraped Companies ({scrapedCompanies.length})
                </div>
                <div className="relative">
                  <Search className="pointer-events-none absolute top-1.5 left-2.5 h-3.5 w-3.5 text-slate-400" />
                  <input
                    type="text"
                    value={companyFilter}
                    onChange={(e) => setCompanyFilter(e.target.value)}
                    placeholder="Filter scraped companies..."
                    className="rounded-md border border-slate-300 bg-white py-1 pr-2.5 pl-7 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {filteredScraped.map((c) => (
                  <button
                    key={c.company_id}
                    type="button"
                    onClick={() => {
                      setCompanyId(c.company_id);
                      setCompany(c.company_name);
                      setWebsite(c.website);
                      setShowAllParents(false);
                    }}
                    className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs font-medium transition ${
                      companyId === c.company_id
                        ? "border-indigo-600 bg-indigo-600 text-white"
                        : "border-indigo-200 bg-white text-indigo-800 hover:bg-indigo-50"
                    }`}
                  >
                    <span>{c.company_name}</span>
                    {c.city && (
                      <span className={`text-[10px] ${companyId === c.company_id ? "text-indigo-100" : "text-slate-400"}`}>
                        ({c.city})
                      </span>
                    )}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-12">
            <div className="sm:col-span-4">
              <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                Target Company (Agency / Vendor)
              </label>
              <input
                type="text"
                required
                value={company}
                onChange={(e) => {
                  setCompany(e.target.value);
                  setCompanyId("");
                }}
                placeholder="e.g. Schbang or Webchutney"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="sm:col-span-5">
              <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                Target Company Website
              </label>
              <div className="relative mt-1">
                <Globe className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-slate-400" />
                <input
                  type="url"
                  required
                  value={website}
                  onChange={(e) => setWebsite(e.target.value)}
                  placeholder="https://www.exampleagency.com/"
                  className="w-full rounded-lg border border-slate-300 bg-white py-2 pr-3 pl-9 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
                />
              </div>
            </div>

            <div className="sm:col-span-3">
              <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                Max Pages to Crawl
              </label>
              <input
                type="number"
                min={1}
                max={15}
                value={maxPages}
                onChange={(e) => setMaxPages(Number(e.target.value) || 8)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={useLlm}
                onChange={(e) => setUseLlm(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-indigo-600"
              />
              <span>
                Use AI structuring ({health?.llm_provider || "auto"}) on top of DOM/logo/link extraction
              </span>
            </label>

            <button
              type="submit"
              disabled={discovering || !company.trim() || !website.trim()}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
            >
              {discovering ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Crawling Portfolio &amp; Extracting Clients...
                </>
              ) : (
                <>
                  <Sparkles className="h-3.5 w-3.5" />
                  Discover Clients
                </>
              )}
            </button>
          </div>

          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              {error}
            </div>
          )}

          {lastResult && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-4 py-3 text-xs text-emerald-950">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <strong>{lastResult.clients_discovered}</strong> client(s) discovered for{" "}
                  <strong>{lastResult.parent_company}</strong> from{" "}
                  <strong>{lastResult.pages_crawled}</strong> crawled page(s).
                </div>
                <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-emerald-800">
                  <span>Mode: {lastResult.extraction_method}</span>
                  {lastResult.llm_calls > 0 && (
                    <span>
                      | AI Tokens: {lastResult.llm_input_tokens} in / {lastResult.llm_output_tokens} out
                    </span>
                  )}
                </div>
              </div>
              {lastResult.warnings.length > 0 && (
                <ul className="mt-1.5 list-disc pl-4 text-[11px] text-amber-800">
                  {lastResult.warnings.map((w, idx) => (
                    <li key={idx}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </form>
      </div>

      {/* Results List */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <div className="flex items-center gap-3">
            <h3 className="text-sm font-semibold text-slate-900">
              Discovered Client Prospects ({clients.length})
            </h3>
            {!embedded && (
              <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setShowAllParents(false)}
                  disabled={!website.trim()}
                  className={`rounded-md px-2.5 py-1 font-medium transition ${
                    !showAllParents ? "bg-white text-indigo-700 shadow-2xs" : "text-slate-600"
                  } disabled:opacity-40`}
                >
                  This Company
                </button>
                <button
                  type="button"
                  onClick={() => setShowAllParents(true)}
                  className={`rounded-md px-2.5 py-1 font-medium transition ${
                    showAllParents ? "bg-white text-indigo-700 shadow-2xs" : "text-slate-600"
                  }`}
                >
                  All Saved Clients
                </button>
              </div>
            )}
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Search client, industry, service..."
              className="rounded-lg border border-slate-300 bg-white py-1.5 pr-3 pl-8 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
            />
          </div>
        </div>

        {clients.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-500">
            No discovered clients saved for this filter yet. Enter a company website above and click{" "}
            <strong>Discover Clients</strong>.
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            {clients.map((cl) => {
              const isBusy = enrichingId === cl.client_id;
              const msg = enrichMessage[cl.client_id];
              return (
                <div
                  key={cl.client_id}
                  className="rounded-xl border border-slate-200 bg-slate-50/40 p-4 transition hover:border-slate-300"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-bold text-slate-900">{cl.client_name}</span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
                            REL_BADGE[cl.relationship_type] || "border-slate-200 bg-white text-slate-600"
                          }`}
                        >
                          {cl.relationship_type.replace("_", " ")}
                        </span>
                        <span className="rounded bg-slate-200/70 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                          {EV_LABEL[cl.evidence_type] || cl.evidence_type}
                        </span>
                        <span className="font-mono text-[10px] text-slate-500">
                          {Math.round((cl.confidence || 0) * 100)}% conf
                        </span>
                        {cl.enrichment_status === "researched" && (
                          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                            <CheckCircle2 className="h-3 w-3" /> CDE Researched
                          </span>
                        )}
                        {cl.enrichment_status === "enriched" && (
                          <span className="inline-flex items-center gap-1 rounded-full border border-sky-200 bg-sky-50 px-2 py-0.5 text-[10px] font-semibold text-sky-700">
                            <CheckCircle2 className="h-3 w-3" /> Contacts Enriched
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                        <span>
                          Client of: <strong className="text-slate-800">{cl.parent_company_name}</strong>
                        </span>
                        {cl.client_industry && (
                          <span>
                            Industry: <strong className="text-slate-800">{cl.client_industry}</strong>
                          </span>
                        )}
                        {cl.service_provided && (
                          <span>
                            Service Bought: <strong className="text-indigo-700">{cl.service_provided}</strong>
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {cl.client_cde_run_id ? (
                        <button
                          type="button"
                          onClick={() => onOpenCdeRun(cl.client_cde_run_id)}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
                        >
                          Open CDE Dossier
                          <ExternalLink className="h-3 w-3" />
                        </button>
                      ) : (
                        <>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleEnrich(cl, false)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                          >
                            {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Phone className="h-3 w-3" />}
                            Enrich Contacts
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleEnrich(cl, true)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                          >
                            {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
                            Enrich &amp; Deep Research (CDE)
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        title="Remove false positive / unwanted entry"
                        onClick={() => void handleDeleteClient(cl.client_id)}
                        className="inline-flex items-center rounded-lg border border-slate-200 bg-white p-1.5 text-slate-400 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Evidence quote */}
                  <div className="mt-2.5 rounded-lg border border-slate-200/80 bg-white px-3 py-2 text-xs text-slate-600">
                    <span className="font-semibold text-slate-700">Proof:</span> {cl.evidence_snippet}{" "}
                    {cl.evidence_url && (
                      <a
                        href={cl.evidence_url}
                        target="_blank"
                        rel="noreferrer"
                        className="ml-1 inline-flex items-center gap-0.5 text-indigo-600 hover:underline"
                      >
                        Source <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>

                  {/* Enriched Contact Strip or Website Override */}
                  <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-slate-700">
                    {cl.client_website ? (
                      <a
                        href={cl.client_website}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:underline"
                      >
                        <Globe className="h-3.5 w-3.5" />
                        {cl.client_website}
                      </a>
                    ) : (
                      <input
                        type="url"
                        value={websiteOverrides[cl.client_id] || ""}
                        onChange={(e) =>
                          setWebsiteOverrides((prev) => ({ ...prev, [cl.client_id]: e.target.value }))
                        }
                        placeholder="Optional: paste client website URL if auto-lookup fails"
                        className="w-72 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
                      />
                    )}
                    {cl.client_phone && (
                      <span className="inline-flex items-center gap-1 font-mono text-emerald-700">
                        <Phone className="h-3.5 w-3.5" />
                        {cl.client_phone}
                      </span>
                    )}
                    {cl.client_email && (
                      <span className="inline-flex items-center gap-1 font-mono text-slate-700">
                        <Mail className="h-3.5 w-3.5" />
                        {cl.client_email}
                      </span>
                    )}
                    {cl.client_city && (
                      <span className="inline-flex items-center gap-1 text-slate-600">
                        <MapPin className="h-3.5 w-3.5" />
                        {cl.client_city}
                      </span>
                    )}
                    {cl.client_contact_person && (
                      <span className="inline-flex items-center gap-1 text-slate-700">
                        <User className="h-3.5 w-3.5" />
                        {cl.client_contact_person}
                        {cl.client_contact_role ? ` (${cl.client_contact_role})` : ""}
                      </span>
                    )}
                  </div>

                  {msg && msg.text && (
                    <div
                      className={`mt-2 rounded-md px-3 py-1.5 text-xs ${
                        msg.ok
                          ? "border border-emerald-200 bg-emerald-50 text-emerald-800"
                          : "border border-rose-200 bg-rose-50 text-rose-700"
                      }`}
                    >
                      {msg.text}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
