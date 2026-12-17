import type {
  ClientDiscoverResponse,
  ClientEnrichResponse,
  DakiniCompany,
  DiscoveredClient,
  EvidenceResponse,
  ExecutedAction,
  HealthResponse,
  ICPInfo,
  ReportResponse,
  RunMetrics,
  RunSummary,
  TraceEvent,
  WorkflowDetail,
} from "./types";

const BASE = "/api/cde";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === "string") {
        detail = body.detail;
      }
    } catch {
      // keep default message
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => request<HealthResponse>("/health"),
  icp: () => request<ICPInfo>("/icp"),
  listCompanies: (city = "", search = "") => {
    const params = new URLSearchParams();
    if (city) params.set("city", city);
    if (search) params.set("search", search);
    const qs = params.toString();
    return request<DakiniCompany[]>(`/companies${qs ? `?${qs}` : ""}`);
  },
  listRuns: () => request<RunSummary[]>("/runs"),
  startRun: (payload: {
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
  }) =>
    request<RunSummary>("/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getRunDetail: (runId: string) => request<WorkflowDetail>(`/runs/${encodeURIComponent(runId)}/detail`),
  getEvidence: (runId: string) => request<EvidenceResponse>(`/runs/${encodeURIComponent(runId)}/evidence`),
  getTrace: (runId: string) => request<TraceEvent[]>(`/runs/${encodeURIComponent(runId)}/trace`),
  getReport: (runId: string) => request<ReportResponse>(`/runs/${encodeURIComponent(runId)}/report`),
  getMetrics: (runId: string) => request<RunMetrics>(`/runs/${encodeURIComponent(runId)}/metrics`),
  syncToCrm: (runId: string) =>
    request<{ success: boolean; message: string; executed_actions: ExecutedAction[] }>(
      `/runs/${encodeURIComponent(runId)}/sync-crm`,
      { method: "POST" },
    ),
  discoverClients: (payload: {
    company: string;
    website: string;
    company_id?: string;
    parent_cde_run_id?: string;
    max_pages?: number;
    use_llm?: boolean;
    tenant_id?: string;
  }) =>
    request<ClientDiscoverResponse>("/clients/discover", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listClients: (params?: {
    parent_company_id?: string;
    parent_cde_run_id?: string;
    parent_website?: string;
    search?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params?.parent_company_id) qs.set("parent_company_id", params.parent_company_id);
    if (params?.parent_cde_run_id) qs.set("parent_cde_run_id", params.parent_cde_run_id);
    if (params?.parent_website) qs.set("parent_website", params.parent_website);
    if (params?.search) qs.set("search", params.search);
    const s = qs.toString();
    return request<DiscoveredClient[]>(`/clients${s ? `?${s}` : ""}`);
  },
  enrichClient: (
    clientId: string,
    payload: {
      website_override?: string;
      city?: string;
      industry?: string;
      run_cde?: boolean;
    },
  ) =>
    request<ClientEnrichResponse>(`/clients/${encodeURIComponent(clientId)}/enrich`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  clientsExportUrl: (parentWebsite = "") =>
    `${BASE}/clients/export${parentWebsite ? `?parent_website=${encodeURIComponent(parentWebsite)}` : ""}`,
  deleteClient: (clientId: string) =>
    request<{ deleted: boolean; client_id: string }>(`/clients/${encodeURIComponent(clientId)}`, {
      method: "DELETE",
    }),
  clearClients: (parentWebsite = "") =>
    request<{ deleted_count: number }>(
      `/clients${parentWebsite ? `?parent_website=${encodeURIComponent(parentWebsite)}` : ""}`,
      { method: "DELETE" },
    ),
};
