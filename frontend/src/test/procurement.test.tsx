import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setActor } from "../api";
import LandedCostView from "../pages/LandedCostView";
import Procurement from "../pages/Procurement";
import RfqView from "../pages/RfqView";
import type { CostRow, RfqDetail, Scenario } from "../types";
import { mockFetch, renderAt } from "./helpers";

const sens = [
  { driver: "price", label: "Supplier price ±10%", low: 549, high: 656, swing: 107, low_delta: -54, high_delta: 53 },
  { driver: "freight", label: "Freight ±20%", low: 603, high: 603, swing: 0, low_delta: 0, high_delta: 0 },
];
const row = (over: Partial<CostRow>): CostRow => ({
  label: "Gulf Granular", supplier_id: "s1", quote_id: "q1", origin: "QA", incoterm: "CFR",
  quoted: { price: 392, currency: "USD", unit: "t" }, inputs: { fx: 1.37, currency: "USD", freight_per_t: 48, insurance_pct: 0.3, duty_pct: 0, payment_days: 60 },
  lane: "ocean + rail", transit_days: 40, lead_time_days: 45,
  components: { goods: 537.04, freight: 0, insurance: 1.61, duty: 0, port_fees: 14, inland: 55, broker: 1.5, payment_terms_credit: -6.18 },
  total: 602.97, value_for_duty: 469.6, notes: [], warnings: [], flags: ["Partial quantity: 4,000 of 5,000 t"], eligible: true,
  sensitivity: sens, vs_target: -17.03, vs_benchmark_pct: -1.5, break_even_price: 404.04, rank: 1,
  explanation: "Lowest landed cost, 94.72 CAD/t below the next option.", ...over,
});
const scenario: Scenario = {
  id: "sc1", client_id: "cl-1", kind: "rfq_comparison", rfq_id: "r1", name: "RFQ-1 quote comparison", commodity_code: "UREA",
  destination: "Saskatoon DC", currency: "CAD", assumptions: { lanes: "lanes.json@2026-12-01", tariffs: "compliance.json@2026-12-01", cost_of_capital_pct: 7 },
  rows: [row({}), row({ label: "Eastern Bloc", origin: "BY", rank: null, eligible: false, total: 590, flags: ["Sanctioned origin BY: excluded from ranking"], explanation: "Not ranked" })],
  summary: { best: "Gulf Granular", best_total: 602.97, spread: 0, target: 620, benchmark: 612.4, benchmark_label: "UREA SK 612.40", benchmark_observation_id: "o1", options: 2, eligible: 1, top_driver: "Supplier price ±10%", annual_volume: 60000, annual_saving_vs_target: 1021800 },
  created_by: "am@x", created_at: "2026-12-22T10:00:00Z",
};

describe("landed-cost table", () => {
  it("shows ranked rows with breakdown, flags, unranked sanctioned option and expandable sensitivity", async () => {
    mockFetch({ "GET /landed-cost/sc1": scenario });
    renderAt("/landed-cost/sc1", "/landed-cost/:scenarioId", <LandedCostView />);
    expect(await screen.findAllByText("602.97", { selector: "strong" })).toHaveLength(2); // summary tile + row total
    expect(screen.getByText("Partial quantity: 4,000 of 5,000 t")).toBeInTheDocument();
    expect(screen.getByText("Sanctioned origin BY: excluded from ranking")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "UREA SK 612.40" })).toHaveAttribute("href", "/provenance/observation/o1");
    // first row open by default: explanation + tornado + break-even
    expect(screen.getByText(/Lowest landed cost/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Sensitivity around 602.97/ })).toBeInTheDocument();
    expect(screen.getByText("404.04 USD/t")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Gulf Granular" }));
    expect(screen.queryByText(/Lowest landed cost/)).toBeNull();
  });
});

const rfq: RfqDetail = {
  id: "r1", client_id: "cl-1", profile_id: "p1", reference: "RFQ-202612-UREA-001", commodity_code: "UREA", spec: null, hs_code: "310210",
  quantity: 5000, unit: "t", destination: "Saskatoon DC", incoterms: ["CIF", "FCA"], currency: "CAD", payment_terms: "Net 45",
  delivery_start: "2027-01-21T00:00:00Z", delivery_end: "2027-02-20T00:00:00Z", response_due: "2027-01-01T00:00:00Z",
  required_certifications: [], invited_supplier_ids: ["s1"], document: "REQUEST FOR QUOTATION\n--\nDRAFT: not sent.", status: "draft",
  created_by: "am@x", created_at: "2026-12-22T10:00:00Z", quotes: [], suppliers: { s1: "Northgate" }, comparisons: [],
};

describe("RFQ view", () => {
  it("records a quote with its source, then compares", async () => {
    setActor("am@x");
    const calls = mockFetch({
      "GET /rfqs/r1": rfq,
      "POST /rfqs/r1/quotes": { id: "q9" },
      "POST /rfqs/r1/comparison": scenario,
    });
    renderAt("/rfqs/r1", "/rfqs/:rfqId", <RfqView />);
    expect(await screen.findByText(/Draft only: nothing has been sent/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Compare quotes/ })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Price per unit"), "452");
    await userEvent.type(screen.getByLabelText("Where it came from"), "Email 3 Dec");
    await userEvent.click(screen.getByRole("button", { name: "Save quote" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const body = calls.find((c) => c.method === "POST")!.body as Record<string, unknown>;
    expect(body).toMatchObject({ supplier_id: "s1", price: 452, currency: "USD", incoterm: "CIF", source: "Email 3 Dec" });
  });
});

describe("procurement page", () => {
  it("shows monitoring events, acknowledges one, and hides sections not in the deployment", async () => {
    setActor("am@x");
    const dep = { id: "d1", version: 1, status: "approved", profile_id: "p1", capabilities: ["C9", "C10", "C11", "C12"].map((id) => ({ id })) };
    const calls = mockFetch({
      "GET /clients/cl-1": { id: "cl-1", name: "Acme", profiles: [{ id: "p1", data: { demand_lines: [{ commodity_code: "UREA" }], geography: { destinations: ["Saskatoon DC"] } } }], deployments: [dep] },
      "GET /clients/cl-1/monitor-events": [{ id: "e1", rule_id: "r", client_id: "cl-1", observation_id: "o", baseline_observation_id: null, value: 630, baseline_value: null, change_pct: 1.7, message: "UREA in ON is 630.58 CAD/t, 1.7% above the target of 620", status: "open", decided_by: null, decided_at: null, decision_note: null, created_at: "2026-12-22T10:00:00Z" }],
      "GET /clients/cl-1/monitor-rules": [],
      "GET /clients/cl-1/rfqs": [],
      "GET /clients/cl-1/landed-cost": [],
      "GET /clients/cl-1/dossiers": [],
      "GET /suppliers": [],
      "POST /monitor-events/e1/decision": { status: "acknowledged" },
    });
    renderAt("/clients/cl-1/procurement", "/clients/:clientId/procurement", <Procurement />);
    expect(await screen.findByText(/above the target of 620/)).toBeInTheDocument();
    expect(screen.getByText(/not in this client's approved deployment/)).toBeInTheDocument(); // C13
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Acknowledge" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/monitor-events/e1/decision")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ decision: "acknowledge", note: null });
  });
});
