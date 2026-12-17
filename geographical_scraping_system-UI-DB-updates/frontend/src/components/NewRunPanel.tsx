import { useEffect, useState } from "react";
import {
  Briefcase,
  Building2,
  ChevronDown,
  ChevronRight,
  Database,
  Globe,
  Layers,
  Play,
  Search,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api } from "../api";
import type { DakiniCompany, HealthResponse, ICPInfo } from "../types";

interface NewRunPanelProps {
  health: HealthResponse | null;
  icp: ICPInfo | null;
  submitting: boolean;
  error: string | null;
  onStartRun: (payload: {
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
  }) => Promise<void>;
  onCancel?: () => void;
  onOpenClientFinder?: () => void;
}

const PRESETS: Record<string, { company: string; website: string; instruction: string; research_provider: string }> = {
  sarvam: {
    company: "Sarvam AI",
    website: "https://www.sarvam.ai/",
    instruction: "Research the target as a potential B2B customer for the hypothetical ICP.",
    research_provider: "local_corpus",
  },
};

export function NewRunPanel({
  health,
  icp,
  submitting,
  error,
  onStartRun,
  onCancel,
  onOpenClientFinder,
}: NewRunPanelProps) {
  const [company, setCompany] = useState("");
  const [website, setWebsite] = useState("");
  const [companyId, setCompanyId] = useState("");
  const [city, setCity] = useState("");
  const [industry, setIndustry] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [researchProvider, setResearchProvider] = useState("");
  const [requiredSignals, setRequiredSignals] = useState("");
  const [exclusionSignals, setExclusionSignals] = useState("");
  const [asyncMode, setAsyncMode] = useState(false);
  const [forceRefresh, setForceRefresh] = useState(false);
  const [instruction, setInstruction] = useState("");

  const [scrapedCompanies, setScrapedCompanies] = useState<DakiniCompany[]>([]);
  const [companyFilter, setCompanyFilter] = useState("");

  useEffect(() => {
    void api
      .listCompanies("", "")
      .then((list) => setScrapedCompanies(list))
      .catch(() => setScrapedCompanies([]));
  }, []);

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
    .slice(0, 10);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!company.trim() || !website.trim()) return;
    const reqSigs = requiredSignals.split(",").map((s) => s.trim()).filter(Boolean);
    const exclSigs = exclusionSignals.split(",").map((s) => s.trim()).filter(Boolean);
    const customIcp =
      reqSigs.length > 0 || exclSigs.length > 0
        ? {
            icp_name: `${industry.trim() || "Custom"} Campaign ICP (hypothetical, configurable)`,
            industry_category: industry.trim(),
            target_cities: city.trim() ? [city.trim()] : [],
            required_signals: reqSigs,
            exclusion_signals: exclSigs,
          }
        : undefined;
    await onStartRun({
      company: company.trim(),
      website: website.trim(),
      instruction: instruction.trim() || `Deep prospect research and ICP qualification for ${company.trim()}.`,
      company_id: companyId.trim(),
      city: city.trim(),
      industry: industry.trim(),
      research_provider: researchProvider.trim(),
      icp_profile: customIcp,
      async_mode: asyncMode,
      force_refresh: forceRefresh,
    });
  };

  const applyCorpusPreset = (slug: string) => {
    const preset = PRESETS[slug];
    setCompanyId("");
    setCity("");
    setIndustry("");
    if (preset) {
      setCompany(preset.company);
      setWebsite(preset.website);
      setInstruction(preset.instruction);
      setResearchProvider(preset.research_provider);
    } else {
      setCompany(slug.replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()));
      setWebsite(`https://www.${slug}.com/`);
      setResearchProvider("local_corpus");
    }
  };

  const applyDakiniCompany = (comp: DakiniCompany) => {
    setCompanyId(comp.company_id);
    setCompany(comp.company_name);
    setWebsite(comp.website);
    setCity(comp.city || "");
    setIndustry(comp.industry_category || "");
    setResearchProvider("dakini_crawler");
  };

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      {onOpenClientFinder && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-200 bg-indigo-50/60 px-4 py-3 text-xs text-indigo-950">
          <div className="flex items-center gap-2">
            <Briefcase className="h-4 w-4 text-indigo-600" />
            <span>
              Want to find <strong>who a company&apos;s clients are</strong> instead of researching the company itself?
            </span>
          </div>
          <button
            type="button"
            onClick={onOpenClientFinder}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
          >
            Open Client Finder →
          </button>
        </div>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-indigo-600">
              <Sparkles className="h-3.5 w-3.5" />
              Single-Company Deep Research
            </div>
            <h2 className="mt-1 text-lg font-semibold text-slate-900">
              Research &amp; Qualify a Target Prospect
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Crawls this company&apos;s website, extracts offerings &amp; decision-makers, scores ICP fit (0–100), and generates a prospect research report.
            </p>
          </div>
          {onCancel && (
            <button
              type="button"
              onClick={onCancel}
              className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
            >
              Back to Run
            </button>
          )}
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4">
          {scrapedCompanies.length > 0 && (
            <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                  <Building2 className="h-3.5 w-3.5 text-indigo-600" />
                  Quick Pick from Scraped Companies ({scrapedCompanies.length})
                </div>
                <div className="relative">
                  <Search className="pointer-events-none absolute top-1.5 left-2.5 h-3.5 w-3.5 text-slate-400" />
                  <input
                    type="text"
                    value={companyFilter}
                    onChange={(e) => setCompanyFilter(e.target.value)}
                    placeholder="Filter..."
                    className="rounded-md border border-slate-300 bg-white py-1 pr-2.5 pl-7 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {filteredScraped.map((c) => (
                  <button
                    key={c.company_id}
                    type="button"
                    onClick={() => applyDakiniCompany(c)}
                    className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs font-medium transition ${
                      companyId === c.company_id
                        ? "border-indigo-600 bg-indigo-600 text-white"
                        : "border-slate-200 bg-white text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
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

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                Target Company Name
              </label>
              <input
                type="text"
                required
                value={company}
                onChange={(e) => {
                  setCompany(e.target.value);
                  setCompanyId("");
                }}
                placeholder="e.g. Acme Health or Schbang"
                className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-2xs focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                Official Website URL
              </label>
              <div className="relative mt-1.5">
                <Globe className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-slate-400" />
                <input
                  type="url"
                  required
                  value={website}
                  onChange={(e) => setWebsite(e.target.value)}
                  placeholder="https://www.company.com/"
                  className="w-full rounded-lg border border-slate-300 bg-white py-2 pr-3 pl-9 text-sm text-slate-900 shadow-2xs focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
                />
              </div>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                City <span className="font-normal text-slate-400">(optional)</span>
              </label>
              <input
                type="text"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                placeholder="e.g. Mumbai"
                className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-2xs focus:border-indigo-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                Industry <span className="font-normal text-slate-400">(optional)</span>
              </label>
              <input
                type="text"
                value={industry}
                onChange={(e) => setIndustry(e.target.value)}
                placeholder="e.g. Healthcare, SaaS, Digital Marketing"
                className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-2xs focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          {/* Collapsible Advanced Options (ICP Signals, Provider, Async, Demo Corpora) */}
          <div className="rounded-lg border border-slate-200 bg-slate-50/50">
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="flex w-full items-center justify-between px-3.5 py-2.5 text-xs font-semibold text-slate-700 hover:bg-slate-100/60"
            >
              <span className="inline-flex items-center gap-1.5">
                {showAdvanced ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                Advanced Options (ICP Signals, Research Provider, Demo Presets)
              </span>
              <span className="font-mono text-[10px] font-normal text-slate-400">
                {showAdvanced ? "Hide" : "Optional"}
              </span>
            </button>

            {showAdvanced && (
              <div className="space-y-4 border-t border-slate-200 p-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div>
                    <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                      Campaign ICP Signals (comma-separated)
                    </label>
                    <input
                      type="text"
                      value={requiredSignals}
                      onChange={(e) => setRequiredSignals(e.target.value)}
                      placeholder="e.g. cloud, SEO, SOC 2"
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                      Exclusion Signals (comma-separated)
                    </label>
                    <input
                      type="text"
                      value={exclusionSignals}
                      onChange={(e) => setExclusionSignals(e.target.value)}
                      placeholder="e.g. training institute, internship"
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div>
                    <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                      Research Provider
                    </label>
                    <select
                      value={researchProvider}
                      onChange={(e) => setResearchProvider(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                    >
                      <option value="">Default ({health?.research_provider ?? "auto"})</option>
                      <option value="dakini_crawler">dakini_crawler (Live Crawl + DB)</option>
                      <option value="local_corpus">local_corpus (Saved Test Corpus)</option>
                      <option value="tavily">tavily (Web Search API)</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                      Run Note (Optional)
                    </label>
                    <input
                      type="text"
                      value={instruction}
                      onChange={(e) => setInstruction(e.target.value)}
                      placeholder="Optional note displayed on the report header"
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-5 text-xs text-slate-700">
                  <label className="inline-flex items-center gap-2 font-medium">
                    <input
                      type="checkbox"
                      checked={asyncMode}
                      onChange={(e) => setAsyncMode(e.target.checked)}
                      className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                    />
                    Run in background
                  </label>
                  <label className="inline-flex items-center gap-2 font-medium">
                    <input
                      type="checkbox"
                      checked={forceRefresh}
                      onChange={(e) => setForceRefresh(e.target.checked)}
                      className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                    />
                    Force fresh crawl (ignore cached run)
                  </label>
                </div>

                {health?.available_corpora && health.available_corpora.length > 0 && (
                  <div className="rounded-md border border-slate-200 bg-white p-2.5">
                    <div className="flex items-center gap-1.5 text-[11px] font-medium text-slate-600">
                      <Database className="h-3 w-3 text-slate-400" />
                      Offline Demo / Test Presets
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {health.available_corpora.map((slug) => (
                        <button
                          key={slug}
                          type="button"
                          onClick={() => applyCorpusPreset(slug)}
                          className="inline-flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-indigo-50 hover:text-indigo-700"
                        >
                          <span>{PRESETS[slug]?.company ?? slug}</span>
                          <span className="font-mono text-[10px] text-slate-400">({slug})</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {icp && (
                  <div className="grid gap-3 pt-1 md:grid-cols-2">
                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase text-slate-600">
                        <Layers className="h-3.5 w-3.5 text-indigo-500" />
                        Active ICP Profile
                      </div>
                      <div className="mt-1 text-xs font-semibold text-slate-800">{icp.name}</div>
                      <p className="mt-1 text-[11px] text-slate-500">{icp.description}</p>
                    </div>
                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase text-slate-600">
                        <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
                        Scoring Weights
                      </div>
                      <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 text-[11px]">
                        {Object.entries(icp.criteria_weights).map(([name, weight]) => (
                          <div key={name} className="flex justify-between">
                            <span className="font-mono text-slate-600">{name}</span>
                            <span className="font-semibold text-slate-800">{weight}%</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700">
              {error}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="text-xs text-slate-500">
              AI: <span className="font-mono font-medium text-slate-700">{health?.llm_provider ?? "none"}</span>
            </div>
            <button
              type="submit"
              disabled={submitting || !company.trim() || !website.trim()}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {submitting ? "Researching Company..." : "Research This Company"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
