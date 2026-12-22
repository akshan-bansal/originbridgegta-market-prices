import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setActor } from "../api";
import Inbox from "../pages/Inbox";
import { Outcomes } from "../pages/Operations";
import type { OutboundAction, OutcomesReport } from "../types";
import { mockFetch, renderAt } from "./helpers";

const action = (over: Partial<OutboundAction> = {}): OutboundAction => ({
  id: "a1", client_id: "cl-1", kind: "message", capability_id: "C15", purpose: "information_chase",
  subject: "Qualification information for Gulf Granular", body: "Dear team,\n\nDRAFT: not sent.", recipients: ["export@gulf.invalid"],
  related_type: "supplier_dossier", related_id: "d1", supplier_id: "s1", amount: null, currency: null,
  approver_group: "external_comms", allowed_approvers: ["ops.lead@sample.invalid"], status: "pending_approval",
  delivery_status: "not_sent", drafted_by: "system:surveillance", decided_by: null, decided_at: null, decision_note: null,
  surveillance_run_id: "run1", created_at: "2026-12-22T10:00:00Z", ...over,
});

describe("approval inbox", () => {
  it("only lets a named approver approve, and says nothing is sent", async () => {
    setActor("someone@else.invalid");
    mockFetch({ "GET /inbox": [action()], "POST /outbound/a1/decision": action({ status: "approved" }) });
    renderAt("/inbox", "/inbox", <Inbox />);
    expect(await screen.findByText("Qualification information for Gulf Granular")).toBeInTheDocument();
    expect(screen.getByText(/never sent/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
    expect(screen.getByText(/drafted by system:surveillance/)).toBeInTheDocument();
  });

  it("sends the approver's decision with their name", async () => {
    setActor("ops.lead@sample.invalid");
    const calls = mockFetch({ "GET /inbox": [action()], "POST /outbound/a1/decision": action({ status: "approved" }) });
    renderAt("/inbox", "/inbox", <Inbox />);
    const reject = await screen.findByRole("button", { name: "Reject" });
    expect(reject).toBeDisabled(); // needs a note
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toEqual({ decision: "approve", note: null });
    expect(post.headers["X-Actor"]).toBe("ops.lead@sample.invalid");
  });
});

const report: OutcomesReport = {
  client_id: "cl-1", deployment_id: "dep1", deployment_version: 1, ruleset_version: "2026.12-1", computed_at: "2026-12-22T10:00:00Z",
  headline: { annual_savings_found: 1021800, currency: "CAD", alert_precision: 0.5, supplier_response_rate: 1, agent_outputs_accepted: 2, agent_outputs_rejected: 1, outbound_sent: 0 },
  capabilities: [
    { id: "C11", name: "Landed-cost scenarios", tier: "advise", rule: "R11", source: "rules", status: "built", measured: true,
      feedback: { positive: 0, negative: 0, rate: null },
      metrics: { scenarios: 1, annual_savings_found: 1021800, savings: [{ commodity: "UREA", baseline: 620, currency: "CAD", best_landed: 602.97, saving_per_t: 17.03, annual_saving: 1021800, basis: "no baseline recorded: using the client's target price", scenario_id: "sc1", annual_volume: 60000 }] } },
    { id: "C17", name: "Conditional alerts", tier: "act", rule: "R17", source: "rules", status: "built", measured: true,
      feedback: { positive: 1, negative: 1, rate: 0.5 }, metrics: { alerts: 1, opportunities: 1, acted: 1, dismissed: 1, alert_precision: 0.5, by_condition: {} } },
  ],
  rules: [{ rule: "R11", capabilities: ["C11"], positive: 0, negative: 0, rate: null, evidence: 0 },
    { rule: "R17", capabilities: ["C17"], positive: 1, negative: 1, rate: 0.5, evidence: 2 }],
};

describe("outcomes report", () => {
  it("shows headline numbers, savings with their basis, and rows per capability and per rule", async () => {
    mockFetch({ "GET /deployments/dep1/outcomes": report });
    renderAt("/d", "/d", <Outcomes deploymentId="dep1" />);
    expect(await screen.findAllByText("1,021,800")).toHaveLength(2); // headline + savings row
    expect(screen.getByText(/using the client's target price/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "602.97" })).toHaveAttribute("href", "/landed-cost/sc1");
    expect(screen.getByText("Conditional alerts")).toBeInTheDocument();
    expect(screen.getByText(/alert precision: 50%/)).toBeInTheDocument();
    expect(screen.getByText("no evidence yet")).toBeInTheDocument();
    expect(screen.getByText(/messages sent/)).toBeInTheDocument();
  });
});
