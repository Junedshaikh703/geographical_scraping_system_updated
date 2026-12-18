export type RunStatus = "RUNNING" | "COMPLETED" | "FAILED";

export type StageStatus = "PENDING" | "IN_PROGRESS" | "COMPLETED" | "FAILED";

export type ClaimKind = "FACT" | "INFERENCE" | "UNKNOWN";

export type VerificationStatus =
  | "CONFIRMED"
  | "SINGLE_SOURCE_OFFICIAL"
  | "SINGLE_SOURCE_PRESS"
  | "CONFLICTING"
  | "POSSIBLY_OUTDATED"
  | "INFERRED"
  | "UNVERIFIED";

export interface HealthResponse {
  status: string;
  llm_provider: string;
  research_provider: string;
  available_corpora: string[];
}

export interface ICPInfo {
  name: string;
  description: string;
  capabilities: string[];
  criteria_weights: Record<string, number>;
  tiers: { threshold: number; name: string }[];
}

export interface RunSummary {
  run_id: string;
  company_id?: string;
  company: string;
  website: string;
  city?: string;
  industry?: string;
  research_provider?: string;
  campaign_id?: string;
  icp_id?: string;
  unified_priority_score?: number | null;
  priority_band?: string;
  deduplicated?: boolean;
  instruction: string;
  status: RunStatus;
  current_stage: string | null;
  created_at: string;
  stages_completed: number;
  total_stages: number;
  reported_score: number | null;
  reported_tier: string | null;
  open_issues_count: number;
  executed_actions?: ExecutedAction[];
}

export interface ExecutedAction {
  step_id: string;
  actor: string;
  message: string;
  executed_at: string;
}

export interface DakiniCompany {
  company_id: string;
  company_name: string;
  industry_category: string;
  industry_subcategory?: string;
  city: string;
  state: string;
  website: string;
  phone?: string;
  email?: string;
  lead_quality_score?: number;
  cde_run_id?: string;
  bda_status?: string;
  cde_score?: number;
  cde_tier?: string;
  unified_priority_score?: number;
  priority_band?: string;
}

export interface DiscoveredClient {
  client_id: string;
  parent_company_key: string;
  parent_company_id: string;
  parent_company_name: string;
  parent_website: string;
  parent_cde_run_id: string;
  client_name: string;
  normalized_client_name: string;
  client_website: string;
  client_industry: string;
  service_provided: string;
  relationship_type: "client" | "case_study" | "testimonial" | "partner" | string;
  evidence_type: "case_study_text" | "testimonial" | "client_logo" | "portfolio_link" | string;
  evidence_url: string;
  evidence_snippet: string;
  confidence: number;
  extraction_method: string;
  enrichment_status: "discovered" | "enriched" | "researched" | "failed" | string;
  client_company_id: string;
  client_cde_run_id: string;
  client_phone: string;
  client_email: string;
  client_city: string;
  client_contact_person: string;
  client_contact_role: string;
  tenant_id: string;
  discovered_at: string;
  updated_at: string;
}

export interface ClientDiscoverResponse {
  parent_company: string;
  parent_website: string;
  parent_company_id: string;
  parent_cde_run_id: string;
  pages_crawled: number;
  crawled_urls: string[];
  extraction_method: string;
  llm_calls: number;
  llm_input_tokens: number;
  llm_output_tokens: number;
  clients_discovered: number;
  clients: DiscoveredClient[];
  warnings: string[];
}

export interface ClientEnrichResponse {
  success: boolean;
  error?: string;
  client: DiscoveredClient | null;
  company: DakiniCompany | null;
  cde_run: RunSummary | null;
}

export interface EvidenceRef {
  source_id: string;
  url: string;
  quote: string;
}

export interface Claim {
  id: string;
  topic: string;
  text: string;
  kind: ClaimKind;
  evidence: EvidenceRef[];
  basis_claim_ids: string[];
}

export interface Issue {
  code: string;
  severity: "critical" | "major" | "minor";
  message: string;
  claim_id?: string | null;
}

export interface Opportunity {
  id: string;
  title: string;
  icp_capability: string;
  fit: "STRONG" | "MODERATE" | "WEAK";
  rationale: string;
  basis_claim_ids: string[];
  counter_considerations: string;
}

export interface DiscoveryOutput {
  company_name: string;
  official_website: string;
  industry: string;
  business_model: string;
  claims: Claim[];
  products: string[];
  opportunities: Opportunity[];
  missing_information: string[];
  sources_used: string[];
}

export interface ResearchOutput {
  claims: Claim[];
  opportunities: Opportunity[];
  pain_points: Opportunity[];
  topics_covered: string[];
  unknowns: string[];
  flags: string[];
  sources_used: string[];
}

export interface Person {
  name: string;
  title: string;
  relevance: "HIGH" | "MEDIUM" | "LOW";
  relevance_reason: string;
  evidence: EvidenceRef[];
  contact: {
    email?: string | null;
    phone?: string | null;
    evidence_quote?: string | null;
  };
  title_conflict: boolean;
}

export interface DecisionMakerOutput {
  people: Person[];
  rejected_candidates: string[];
  unknowns: string[];
}

export interface CriterionScore {
  name: string;
  weight: number;
  score: number;
  status?: "MET" | "PARTIAL" | "UNMET" | "UNKNOWN";
  rationale: string;
  basis_claim_ids: string[];
}

export interface QualificationOutput {
  icp_name: string;
  criteria: CriterionScore[];
  total_score: number;
  tier: string;
  fit_gaps: string[];
  uncertainties: string[];
  demand_vs_capability_note: string;
}

export interface ConflictValue {
  value: string;
  source_id: string;
  url: string;
  quote: string;
}

export interface Conflict {
  attribute: string;
  kind: "CONTRADICTION" | "POSSIBLY_OUTDATED";
  values: ConflictValue[];
  resolution: "UNRESOLVED";
  note: string;
}

export interface VerifiedItem {
  claim_id: string;
  status: VerificationStatus;
  confidence: number;
  corroborating_sources: string[];
  note: string;
}

export interface VerificationOutput {
  items: VerifiedItem[];
  conflicts: Conflict[];
  critical_checks: Record<string, string>;
  affected_claim_ids: string[];
}

export interface NextStep {
  id: string;
  action: string;
}

export interface ReportOutput {
  markdown: string;
  sections: string[];
  conclusions: { text: string; basis_claim_ids: string[] }[];
  next_steps: NextStep[];
  cited_claim_ids: string[];
  reported_score: number;
  reported_tier: string;
}

export interface Attempt {
  n: number;
  output: Record<string, unknown> | null;
  error: string | null;
  started_at: string;
  work_seconds: number;
}

export interface StageState {
  name: string;
  status: StageStatus;
  phase: "WORK" | "DONE";
  attempts: Attempt[];
  max_retries: number;
  failure_reason: string | null;
  approved_output: Record<string, unknown> | null;
  pending_feedback: Issue[];
  cycle_start: number;
}

export interface WorkflowDetail {
  run_id: string;
  company_id?: string;
  company: string;
  website: string;
  city?: string;
  industry?: string;
  research_provider?: string;
  campaign_id?: string;
  icp_id?: string;
  unified_priority_score?: number | null;
  priority_band?: string;
  instruction: string;
  status: RunStatus;
  current_stage: string | null;
  stages: Record<string, StageState>;
  open_issues: Issue[];
  executed_actions?: ExecutedAction[];
  created_at: string;
  route: string;
}

export interface EvidenceDoc {
  source_id: string;
  url: string;
  title: string;
  publisher: string;
  source_type: "OFFICIAL" | "PRESS" | "AGGREGATOR" | "OTHER";
  published_date: string | null;
  retrieved_at: string;
  retrieval_method: string;
  fidelity_note: string;
  text: string;
}

export interface EvidenceResponse {
  docs: EvidenceDoc[];
  unavailable: Record<string, string>;
  error?: string;
}

export interface TraceEvent {
  ts: string;
  type: string;
  stage: string | null;
  agent: string | null;
  [key: string]: unknown;
}

export interface ReportResponse {
  markdown: string;
  status: RunStatus;
  next_steps: NextStep[];
}

export interface RunMetrics {
  agent_task_success_rate: number | null;
  total_retries: number;
  attempts_per_stage: Record<string, number>;
  unsupported_claim_rate: number | null;
  fact_claims_reverified: number;
  source_coverage: {
    fact_claims_with_verified_quote: string;
    claims_corroborated_by_2plus_sources: string;
    corroboration_rate: number | null;
    distinct_sources_cited: string;
  };
  research_completeness: {
    topics_covered: string;
    ratio: number;
    missing: string[];
  };
  workflow_completed: boolean;
  stages_completed: string;
  latency_seconds: {
    per_stage_work: Record<string, number>;
    total_agent_seconds: number;
    wall_clock_seconds: number | null;
  };
  qualification_consistency?: {
    runs: number;
    scores: number[];
    stdev: number;
    consistent: boolean;
  };
  tokens_and_cost: {
    llm_calls: number;
    note?: string;
    input_tokens?: number;
    output_tokens?: number;
    estimated_cost_usd?: number;
  };
}

export const PIPELINE_STAGES = [
  "discovery",
  "research",
  "decision_makers",
  "qualification",
  "verification",
  "reporting",
] as const;

export const STAGE_LABELS: Record<string, string> = {
  discovery: "Discovery",
  research: "Research",
  decision_makers: "Decision Makers",
  qualification: "Qualification",
  verification: "Verification",
  reporting: "Reporting",
};

export function getStageOutput<T>(run: WorkflowDetail, stage: string): T | undefined {
  return (run.stages[stage]?.approved_output ?? undefined) as unknown as T | undefined;
}
