import type { Deployment, Observation } from "../types";

export const deployment: Deployment = {
  id: "dep-1", client_id: "cl-1", profile_id: "pr-1", version: 1, status: "proposed", ruleset_version: "2026.12-m1.1",
  signals: { cross_border: { value: true, evidence: "origins outside CA: US, QA" }, seller_side: { value: false, evidence: "role buyer" } },
  capabilities: [
    { id: "C1", name: "Commodity & source registry", phase: 1, tier: "core", reason: "Every demand line needs records", rule: "R1",
      triggered_by: { has_demand_lines: "2 demand line(s): UREA, POTASH" }, config: { commodities: ["UREA", "POTASH"] }, status: "built" },
    { id: "C11", name: "Landed-cost scenarios", phase: 3, tier: "advise", reason: "Imports make landed cost the real comparison", rule: "R11",
      triggered_by: { cross_border: "origins outside CA: US, QA" }, config: { currencies: ["CAD", "USD"] }, status: "planned" },
  ],
  excluded: [{ id: "C13", name: "Buyer-supplier matching", reason: "Not triggered (seller_side: role buyer)" }],
  approval_rules: { external_comms: ["ops.lead@sample.invalid"] },
  client_summary: "Sample is a buyer of UREA, POTASH.\nNothing is sent without approval.",
  created_by: "am@x", decided_by: null, decided_at: null, decision_note: null, created_at: "2026-12-21T10:00:00Z",
};

export function obs(over: Partial<Observation>): Observation {
  return {
    id: Math.random().toString(36).slice(2), commodity_id: "c", commodity_code: "UREA", region: "ON", metric: "price", value: 600,
    unit: "t", currency: "CAD", observed_at: "2026-10-01T00:00:00Z", source_id: "s", ingestion_run_id: "r", row_number: 1,
    status: "accepted", issues: [], raw: {}, reviewed_by: null, reviewed_at: null, review_note: null, created_at: "2026-10-01T00:00:00Z",
    ...over,
  };
}
