import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setActor } from "../api";
import Agents from "../pages/Agents";
import DeploymentView from "../pages/DeploymentView";
import TaskView from "../pages/TaskView";
import Usage from "../pages/Usage";
import type { AgentTaskDetail, MappingSuggestion } from "../types";
import { deployment } from "./fixtures";
import { mockFetch, renderAt } from "./helpers";

const task: AgentTaskDetail = {
  id: "t-1", client_id: "cl-1", agent: "market", capability_id: "C4", status: "needs_review",
  idempotency_key: "k1", input: { commodity: "UREA" }, attempts: 1, max_attempts: 3, next_attempt_at: null, last_error: null,
  output: {
    summary: "Urea is up in the Gulf.",
    findings: [
      { statement: "US Gulf urea last 410 USD/t", evidence: ["observation:o-1"], confidence: 0.9 },
      { statement: "Made up claim", evidence: ["observation:missing"], confidence: 0.5 },
    ],
    recommendations: [{ action: "Lock Q1 volume", rationale: "Rising trend", evidence: ["observation:o-1"] }],
    caveats: ["Single source"],
  },
  citations: [{ id: "observation:o-1", entity_type: "observation", entity_id: "o-1", label: "UREA US-GULF 2026-12-01 410 USD/t", quality: 0.85 }],
  review: { verdict: "revise", score: 0.6, issues: ["Finding 2 not supported"], finding_checks: [{ index: 0, supported: true, note: "ok" }, { index: 1, supported: false, note: "not in facts" }] },
  confidence: 0.55,
  confidence_breakdown: { reviewer_score: 0.6, reviewer_verdict: "revise", citation_validity: 0.5, data_quality: 0.85, weights: {}, low_confidence: true },
  model: "claude-opus-5-5", prompt_hash: "abcdef0123456789", created_by: "am@x", created_at: "2026-12-20T10:00:00Z",
  started_at: null, finished_at: null, decided_by: null, decided_at: null, decision_note: null,
  model_calls: [{ id: "m1", ts: "2026-12-20T10:00:01Z", client_id: "cl-1", task_id: "t-1", task_class: "analysis", provider: "mock", model: "claude-opus-5-5", prompt_hash: "x", status: "ok", stop_reason: "end_turn", input_tokens: 1200, output_tokens: 300, cache_read_tokens: 0, cache_write_tokens: 0, cost_usd: 0.0108, latency_ms: 12, error: null }],
};

describe("task view", () => {
  it("shows confidence breakdown, evidence links, unsupported findings and model calls", async () => {
    mockFetch({ "GET /tasks/t-1": task });
    renderAt("/tasks/t-1", "/tasks/:taskId", <TaskView />);
    expect(await screen.findByText("Urea is up in the Gulf.")).toBeInTheDocument();
    expect(screen.getByText("low confidence")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument(); // citation validity
    const links = screen.getAllByRole("link", { name: "UREA US-GULF 2026-12-01 410 USD/t" });
    expect(links[0]).toHaveAttribute("href", "/provenance/observation/o-1");
    expect(screen.getByText("observation:missing")).toBeInTheDocument(); // flagged unknown citation
    expect(screen.getByText("unsupported")).toBeInTheDocument();
    expect(screen.getByText("Finding 2 not supported")).toBeInTheDocument();
    expect(screen.getAllByText("$0.0108")).toHaveLength(2);
  });

  it("approves with X-Actor and requires a note to reject", async () => {
    setActor("am@x");
    const calls = mockFetch({ "GET /tasks/t-1": task, "POST /tasks/t-1/decision": { ...task, status: "approved" } });
    renderAt("/tasks/t-1", "/tasks/:taskId", <TaskView />);
    expect(await screen.findByRole("button", { name: "Reject" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.headers["X-Actor"]).toBe("am@x");
    expect(post.body).toEqual({ decision: "approve", note: null });
  });
});

describe("agents page", () => {
  it("lists agents with the deployment gate and starts a task with an idempotency key", async () => {
    setActor("am@x");
    const calls = mockFetch({
      "GET /clients/cl-1": { id: "cl-1", name: "Acme", role: "buyer", profiles: [], deployments: [] },
      "GET /clients/cl-1/agents": [
        { name: "market", title: "Market intelligence", description: "d", capability_id: "C4", input_schema: { commodity: "string" }, enabled: true },
        { name: "compliance", title: "Compliance screen", description: "d", capability_id: "C7", input_schema: {}, enabled: false },
      ],
      "GET /tasks": [],
      "GET /commodities": [{ code: "UREA" }],
      "POST /clients/cl-1/tasks": { ...task, status: "queued" },
    });
    renderAt("/clients/cl-1/agents", "/clients/:clientId/agents", <Agents />);
    expect(await screen.findByText("not in deployment")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run compliance/ })).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText("market commodity"), "UREA");
    await userEvent.click(screen.getByRole("button", { name: "Run market intelligence" }));
    await waitFor(() => expect(screen.getByText("elsewhere")).toBeInTheDocument());
    const post = calls.find((c) => c.method === "POST")!;
    const body = post.body as { agent: string; input: Record<string, string>; idempotency_key: string };
    expect(body.agent).toBe("market");
    expect(body.input).toEqual({ commodity: "UREA" });
    expect(body.idempotency_key).toMatch(/[0-9a-f-]{36}/);
  });
});

describe("LLM mapping review on the deployment", () => {
  const sug: MappingSuggestion = {
    id: "s-1", deployment_id: "dep-1", task_id: "t-9", action: "add", capability_id: "C13", tier: "advise",
    justification: "Single supplier dependency", confidence: 0.7, status: "pending",
    decided_by: null, decided_at: null, decision_note: null, created_at: "2026-12-20T10:00:00Z",
  };
  it("accepts a suggestion through its own decision endpoint", async () => {
    setActor("am@x");
    const calls = mockFetch({
      "GET /deployments/dep-1/suggestions": [sug],
      "GET /deployments/dep-1": deployment,
      "POST /mapping-suggestions/s-1/decision": { ...sug, status: "accepted" },
    });
    renderAt("/deployments/dep-1", "/deployments/:deploymentId", <DeploymentView />);
    expect(await screen.findByText("Single supplier dependency")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/mapping-suggestions/s-1/decision")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ decision: "accept", note: null });
  });
});

describe("usage", () => {
  it("shows spend vs budget and sets a budget with PUT", async () => {
    setActor("am@x");
    const calls = mockFetch({
      "GET /usage": { since: "2026-12-01T00:00:00Z", provider: "mock", clients: [{ client_id: "cl-1", client: "Acme", calls: 3, input_tokens: 3000, output_tokens: 900, cost_usd: 0.03, budget_usd: 50, remaining_usd: 49.97, breakdown: [] }] },
      "PUT /clients/cl-1/budget": { client_id: "cl-1", monthly_limit_usd: 20 },
    });
    renderAt("/usage", "/usage", <Usage />);
    expect(await screen.findByText("$49.9700")).toBeInTheDocument();
    const input = screen.getByLabelText("budget for Acme");
    await userEvent.clear(input);
    await userEvent.type(input, "20");
    await userEvent.click(screen.getByRole("button", { name: "Set" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.body).toEqual({ monthly_limit_usd: 20 });
    expect(put.headers["X-Actor"]).toBe("am@x");
  });
});
