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
  cross_check?: CrossCheck | null;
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

// --- Phase 3 procurement

export interface Quote {
  id: string; rfq_id: string; supplier_id: string; price: number; currency: string; unit: string; incoterm: string;
  origin_country: string; named_place: string | null; quantity: number | null; payment_days: number | null;
  lead_time_days: number | null; valid_until: string | null; freight_per_t: number | null; notes: string | null;
  source: string; entered_by: string; created_at: string;
}

export interface Rfq {
  id: string; client_id: string; profile_id: string; reference: string; commodity_code: string; spec: string | null;
  hs_code: string | null; quantity: number; unit: string; destination: string; incoterms: string[]; currency: string;
  payment_terms: string | null; delivery_start: string | null; delivery_end: string | null; response_due: string | null;
  required_certifications: string[]; invited_supplier_ids: string[]; document: string; status: string;
  created_by: string; created_at: string;
}

export interface RfqDetail extends Rfq { quotes: Quote[]; suppliers: Record<string, string>; comparisons: string[] }

export interface SensitivityRow { driver: string; label: string; low: number; high: number; swing: number; low_delta: number; high_delta: number }

export interface CostRow {
  label: string; supplier_id: string | null; quote_id: string | null; origin: string; incoterm: string;
  quoted: { price: number; currency: string; unit: string }; inputs: Record<string, unknown>;
  lane: string | null; transit_days: number | null; lead_time_days: number | null;
  components: Record<string, number>; total: number; value_for_duty: number; notes: string[];
  warnings: string[]; flags: string[]; eligible: boolean; sensitivity: SensitivityRow[];
  vs_target: number | null; vs_benchmark_pct: number | null; break_even_price: number | null;
  rank: number | null; explanation: string;
}

export interface ScenarioSummary {
  best: string | null; best_total: number | null; spread: number; target: number | null; benchmark: number | null;
  benchmark_label: string | null; benchmark_observation_id: string | null; options: number; eligible: number;
  top_driver: string | null; annual_volume: number | null; annual_saving_vs_target: number | null;
  rfq_quantity?: number; rfq_cost_best?: number | null;
}

export interface Scenario {
  id: string; client_id: string; kind: string; rfq_id: string | null; name: string; commodity_code: string;
  destination: string; currency: string; assumptions: Record<string, unknown>; rows: CostRow[];
  summary: ScenarioSummary; created_by: string; created_at: string;
}

export type ScenarioListItem = Omit<Scenario, "rows" | "assumptions" | "client_id">;

export interface DossierListItem { id: string; supplier_id: string; version: number; recommendation: string; created_by: string; created_at: string; supplier_name: string | null; risk: string | null }

export interface Dossier {
  id: string; client_id: string; supplier_id: string; version: number; recommendation: string; created_by: string; created_at: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  content: Record<string, any>;
}

export interface MonitorRule {
  id: string; client_id: string; commodity_code: string; region: string; kind: string; threshold: number;
  currency: string | null; window_days: number; active: boolean; origin: string; created_by: string; description: string;
}

export interface MonitorEvent {
  id: string; rule_id: string; client_id: string; observation_id: string; baseline_observation_id: string | null;
  value: number; baseline_value: number | null; change_pct: number | null; message: string;
  status: "open" | "acknowledged" | "dismissed"; decided_by: string | null; decided_at: string | null;
  decision_note: string | null; created_at: string;
}

export interface Match {
  supplier_id?: string; name: string; country: string | null; status?: string; province?: string; score: number;
  parts?: Record<string, number>; excluded: string | null; reasons: string[]; rank: number | null; citation: string;
}

export interface Matches { client_id: string; commodity: string; side: string; weights: Record<string, number>; matches: Match[]; basis: string }

// --- Phase 4 operations

export interface OutboundAction {
  id: string; client_id: string; kind: "message" | "rfq_dispatch" | "purchase_order" | "payment"; capability_id: string;
  purpose: string; subject: string; body: string; recipients: string[]; related_type: string | null; related_id: string | null;
  supplier_id: string | null; amount: number | null; currency: string | null; approver_group: string; allowed_approvers: string[];
  status: "pending_approval" | "approved" | "rejected" | "cancelled"; delivery_status: string; drafted_by: string;
  decided_by: string | null; decided_at: string | null; decision_note: string | null; surveillance_run_id: string | null; created_at: string;
}

export interface Alert {
  id: string; client_id: string; kind: "alert" | "opportunity"; rule: string; commodity_code: string | null; title: string; body: string;
  conditions: { condition: string; ref: string }[]; value_estimate: number | null; currency: string | null;
  status: "open" | "acted" | "dismissed"; decided_by: string | null; decided_at: string | null; decision_note: string | null;
  surveillance_run_id: string | null; created_at: string;
}

export interface SurveillanceRun {
  id: string; client_id: string; deployment_id: string; trigger: string; started_at: string; finished_at: string | null;
  status: string; steps: { step: string; capability: string; status: string; new?: number; items?: string[]; detail?: string }[];
  summary: Record<string, number>; error: string | null; triggered_by: string;
}

export interface SupplierDocument {
  id: string; client_id: string; supplier_id: string; name: string; status: string; file_name: string | null; file_sha256: string | null;
  expires_at: string | null; checks: { check: string; ok: boolean; detail: string }[]; requested_action_id: string | null;
  received_at: string | null; verified_by: string | null; note: string | null;
}

export interface CapabilityOutcome {
  id: string; name: string; tier: string; rule: string | null; source: string; status: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  metrics: Record<string, any>; feedback: { positive: number; negative: number; rate: number | null }; measured: boolean;
}

export interface OutcomesReport {
  client_id: string; deployment_id: string; deployment_version: number; ruleset_version: string; computed_at: string;
  headline: { annual_savings_found: number | null; currency: string | null; alert_precision: number | null; supplier_response_rate: number | null;
    agent_outputs_accepted: number; agent_outputs_rejected: number; outbound_sent: number };
  capabilities: CapabilityOutcome[];
  rules: { rule: string; capabilities: string[]; positive: number; negative: number; rate: number | null; evidence: number }[];
}

// --------------------------------------------------------------------------- Phase 5 (M6)

/** Size of the capability library (SCOPE.md §4.2, C1-C21). */
export const CAPABILITY_COUNT = 21;

export interface CrossCheck {
  version: string; status: "agrees" | "disagrees" | "single_source" | "not_comparable"; basis?: "level" | "move";
  band?: number; diff?: number; unit?: "pct" | "pts"; enforced?: boolean; note?: string;
  row_move_pct?: number; other_move_pct?: number;
  compared_with: { source: string; observation_id?: string; value?: number; observed_at?: string; commodity?: string;
    region?: string | null; from?: string; to?: string; move_pct?: number }[];
}

export interface ConnectorRun { id: string; started_at: string; status: string; rows_total: number; rows_accepted: number; rows_quarantined: number }
export interface ConnectorStatus {
  key: string; title: string; source: string; source_id: string | null; url: string; licence: string; description: string;
  loads: string; cadence_days: number; params: Record<string, string>; last_run: ConnectorRun | null;
}
export interface ConnectorResult {
  connector: string; source: string; ingestion_run_id: string; rows_total: number; rows_accepted: number;
  rows_quarantined: number; rows_skipped_unchanged: number; mode: "live" | "fixtures";
}
export interface CoverageRow { commodity: string; region: string | null; metric: string; source: string; other_sources: string[]; coverage: "single-source" | "multi-source" }

export interface DemandSignal {
  signal: "official_trend" | "wholesale_signal" | "client_sales"; pct: number | null; score: number | null; label: string;
  latest?: { value: number; citation: string }; citations?: string[];
}
export interface RegionOutlook {
  direction: "up" | "flat" | "down" | "unknown"; confidence: number; score?: number; signals_agree?: boolean;
  signals: DemandSignal[]; citations?: string[]; note?: string;
}
export interface DemandOutlook { commodity: string; method_version: string; regions: Record<string, RegionOutlook> }
export interface DemandOutlookResponse { client_id: string; deployment_version: number; regions: string[]; outlooks: DemandOutlook[] }

export interface FreightRate {
  id: string; carrier: string | null; origin: string; destination: string; mode: string; freight_per_t: number; currency: string;
  insurance_pct: number | null; port_fees_per_t: number | null; inland_per_t: number | null; transit_days: number | null;
  valid_from: string | null; valid_until: string | null; upload_id: string; row_number: number;
}
export interface TradeCheck {
  client_id: string; tariff: { dataset: string; url: string; as_of: string; verified: string };
  lines: { commodity: string;
    hs: { hs_code: string | null; tariff_item?: string; description?: string; status: "ok" | "mismatch" | "not_found" | "missing"; message: string; suggested: string | null };
    duty: { origin: string; rate_pct: number | null; basis: string; verified: boolean; tariff_item: string | null }[] }[];
  lanes: { origin: string; destination: string; rate: FreightRate | null; fallback: string | null }[];
}
export interface UploadResult { upload_id: string; rows: number; loaded: number; errors: { row: number; error: string }[] }

export interface MapChanges {
  compared_with: { deployment_id: string; version: number; ruleset_version: string }; ruleset_changed: boolean;
  added: { id: string; name: string; reason: string; rule: string | null }[]; removed: { id: string; name: string }[];
  tier_changed: { id: string; from: string; to: string }[];
}
