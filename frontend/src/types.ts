// Shapes returned by the IAES API (see backend/src/iaes/api/schemas.py).

export type Role = "buyer" | "seller" | "trader";
export type Tier = "monitor" | "advise" | "operate";
export type Goal = "reduce_cost" | "diversify_supply" | "reduce_risk" | "find_buyers" | "find_suppliers" | "monitor_market";
export const GOALS: Goal[] = ["reduce_cost", "diversify_supply", "reduce_risk", "find_buyers", "find_suppliers", "monitor_market"];
export const FREQUENCIES = ["spot", "weekly", "monthly", "quarterly", "annual"] as const;

export interface PriceBand { min?: number | null; max?: number | null; currency: string; unit?: string }

export interface DemandLine {
  commodity_code: string;
  commodity_name?: string | null;
  spec?: string | null;
  hs_code?: string | null;
  annual_volume?: number | null;
  unit?: string;
  order_frequency?: (typeof FREQUENCIES)[number] | null;
  target_price?: PriceBand | null;
}

export interface SpendThreshold { over: number; currency: string; approvers: string[] }

export interface DemandProfileData {
  company: { name: string; industry?: string | null; role: Role; hq_country?: string | null; operating_regions?: string[]; size?: string | null };
  demand_lines: DemandLine[];
  geography?: { origins?: string[]; excluded_origins?: string[]; destinations?: string[]; destination_country?: string | null; provinces?: string[] };
  commercial?: { incoterms?: string[]; payment_terms?: string | null; contract_type?: "spot" | "term" | "mixed" | null; currencies?: string[] };
  compliance?: { certifications?: string[]; sanctions_restrictions?: string[]; esg_requirements?: string[]; regulated_goods?: boolean };
  current_state?: { existing_suppliers?: string[]; current_landed_cost?: PriceBand | null; pain_points?: string[] };
  goals?: Goal[];
  authority?: { external_comms_approvers?: string[]; transaction_approvers?: string[]; spend_thresholds?: SpendThreshold[] };
  preferences?: { max_tier?: Tier; alert_threshold_pct?: number };
}

export interface FieldProvenance { source: string; confidence: number; confirmed_by?: string | null }

export interface Client { id: string; name: string; industry: string | null; role: Role; hq_country: string | null; created_at: string }

export interface Profile {
  id: string; client_id: string; version: number; status: "draft" | "confirmed" | "superseded";
  data: DemandProfileData; field_provenance: Record<string, FieldProvenance>;
  created_by: string; confirmed_by: string | null; confirmed_at: string | null; created_at: string;
}

export interface Gap { field: string; question: string; blocking: boolean }
export interface GapsOut { profile_id: string; blocking: number; gaps: Gap[] }

export interface EnabledCapability {
  id: string; name: string; phase: number; tier: Tier | "core"; reason: string; rule: string | null;
  triggered_by: Record<string, string>; config: Record<string, unknown>; status: "built" | "planned"; source?: string;
}
export interface ExcludedCapability { id: string; name: string; reason: string }

export interface Deployment {
  id: string; client_id: string; profile_id: string; version: number;
  status: "proposed" | "approved" | "rejected" | "superseded";
  ruleset_version: string; signals: Record<string, { value: boolean; evidence: string }>;
  capabilities: EnabledCapability[]; excluded: ExcludedCapability[];
  approval_rules: Record<string, unknown>; client_summary: string;
  created_by: string; decided_by: string | null; decided_at: string | null; decision_note: string | null; created_at: string;
}

export interface ClientDetail extends Client { profiles: Profile[]; deployments: Deployment[] }

export interface Commodity { id: string; code: string; name: string; category: string | null; unit: string; hs_code: string | null; attributes: Record<string, unknown>; created_at: string }
export interface Supplier { id: string; legal_name: string; country: string | null; province: string | null; certifications: string[]; contacts: Record<string, unknown>[]; commodity_codes: string[]; status: string; risk_flags: string[]; created_at: string }
export interface Source { id: string; name: string; kind: string; reliability_tier: string; url: string | null; licence: string | null; created_at: string }

export interface Issue { code: string; message: string; severity?: string; field?: string }

export interface Observation {
  id: string; commodity_id: string | null; commodity_code: string | null; region: string | null; metric: string;
  value: number | null; unit: string | null; currency: string | null; observed_at: string | null;
  source_id: string; ingestion_run_id: string | null; row_number: number | null;
  status: "accepted" | "quarantined" | "rejected"; issues: Issue[]; raw: Record<string, unknown>;
  reviewed_by: string | null; reviewed_at: string | null; review_note: string | null; created_at: string;
}

export interface IngestionRun {
  id: string; source_id: string; adapter: string; input_ref: string | null; input_sha256: string | null; status: string;
  started_at: string; finished_at: string | null; rows_total: number; rows_accepted: number; rows_quarantined: number;
  error: string | null; triggered_by: string;
}

export interface AuditEntry {
  seq: number; ts: string; actor: string; actor_type: string; action: string; entity_type: string; entity_id: string;
  before: Record<string, unknown> | null; after: Record<string, unknown> | null; note: string | null; prev_hash: string; hash: string;
}

export interface ProvenanceNode {
  entity_type: string; entity_id: string; detail?: string; truncated?: boolean;
  derivations: {
    transform: string; transform_version: string; model: string | null; prompt_hash: string | null;
    details: Record<string, unknown>; created_at: string; inputs: ProvenanceNode[];
  }[];
}

// --- Phase 2 orchestration

export type TaskStatus = "queued" | "running" | "needs_review" | "approved" | "rejected" | "failed";

export interface Citation { id: string; entity_type: string; entity_id: string; label: string; quality?: number; observed_at?: string | null }

export interface AnalysisOutput {
  summary: string;
  findings: { statement: string; evidence: string[]; confidence: number }[];
  recommendations: { action: string; rationale: string; evidence: string[] }[];
  caveats: string[];
}

export interface Review {
  verdict: "pass" | "revise" | "fail"; score: number;
  finding_checks: { index: number; supported: boolean; note: string }[]; issues: string[];
  model?: string | null; prompt_hash?: string | null;
}

export interface ConfidenceBreakdown {
  reviewer_score: number; reviewer_verdict: string | null; citation_validity: number; data_quality: number;
  weights: Record<string, number>; low_confidence: boolean;
}

export interface ModelCall {
  id: string; ts: string; client_id: string | null; task_id: string | null; task_class: string; provider: string; model: string;
  prompt_hash: string; status: string; stop_reason: string | null; input_tokens: number; output_tokens: number;
  cache_read_tokens: number; cache_write_tokens: number; cost_usd: number; latency_ms: number; error: string | null;
}

export interface AgentTask {
  id: string; client_id: string | null; agent: string; capability_id: string | null; status: TaskStatus;
  idempotency_key: string; input: Record<string, unknown>; attempts: number; max_attempts: number;
  next_attempt_at: string | null; last_error: string | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  output: Record<string, any> | null;
  citations: Citation[]; review: Review | null; confidence: number | null; confidence_breakdown: ConfidenceBreakdown | null;
  model: string | null; prompt_hash: string | null; created_by: string; created_at: string;
  started_at: string | null; finished_at: string | null; decided_by: string | null; decided_at: string | null; decision_note: string | null;
}

export interface AgentTaskDetail extends AgentTask { model_calls: ModelCall[] }

export interface ClientAgent { name: string; title: string; description: string; capability_id: string; input_schema: Record<string, string>; enabled: boolean }

export interface MappingSuggestion {
  id: string; deployment_id: string; task_id: string; action: "add" | "remove" | "change_tier"; capability_id: string;
  tier: string | null; justification: string; confidence: number | null; status: "pending" | "accepted" | "rejected" | "stale";
  decided_by: string | null; decided_at: string | null; decision_note: string | null; created_at: string;
}

export interface UsageClient {
  client_id: string | null; client: string; calls: number; input_tokens: number; output_tokens: number; cost_usd: number;
  budget_usd?: number; remaining_usd?: number; breakdown: { model: string; task_class: string; calls: number; cost_usd: number }[];
}
