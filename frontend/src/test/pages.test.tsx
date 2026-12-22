import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setActor } from "../api";
import DeploymentView from "../pages/DeploymentView";
import Intake from "../pages/Intake";
import { deployment } from "./fixtures";
import { mockFetch, renderAt } from "./helpers";

describe("deployment view", () => {
  it("shows enabled capabilities with tier, reason, built/planned status, and excluded ones with reasons", async () => {
    mockFetch({ "GET /deployments/dep-1": deployment });
    renderAt("/deployments/dep-1", "/deployments/:deploymentId", <DeploymentView />);
    expect(await screen.findByText("Landed-cost scenarios")).toBeInTheDocument();
    expect(screen.getByText("Imports make landed cost the real comparison")).toBeInTheDocument();
    expect(screen.getByText("planned")).toBeInTheDocument();
    expect(screen.getByText("built")).toBeInTheDocument();
    expect(screen.getByText("Not triggered (seller_side: role buyer)")).toBeInTheDocument();
    expect(screen.getByText("Nothing is sent without approval.")).toBeInTheDocument();
  });

  it("approves with X-Actor and requires a note to reject", async () => {
    setActor("am@x");
    const calls = mockFetch({
      "GET /deployments/dep-1": deployment,
      "POST /deployments/dep-1/decision": { deployment: { ...deployment, status: "approved" }, provisioned: [{ type: "commodity", code: "UREA", action: "created" }] },
    });
    renderAt("/deployments/dep-1", "/deployments/:deploymentId", <DeploymentView />);
    const reject = await screen.findByRole("button", { name: "Reject" });
    expect(reject).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Approve deployment" }));
    await screen.findByText("commodity UREA: created");
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.headers["X-Actor"]).toBe("am@x");
    expect(post.body).toEqual({ decision: "approve", note: null });
  });
});

describe("intake", () => {
  it("creates the client then a draft profile from the sample", async () => {
    setActor("am@x");
    const calls = mockFetch({
      "POST /clients": { id: "cl-9" },
      "POST /clients/cl-9/profiles": { id: "pr-9" },
    });
    renderAt("/intake", "/intake", <Intake />);
    expect(screen.getByText(/What are the goals/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Load sample client" }));
    expect(screen.getByText("No open questions.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save draft profile" }));
    await waitFor(() => expect(screen.getByText("elsewhere")).toBeInTheDocument());
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual(["POST /clients", "POST /clients/cl-9/profiles"]);
    const body = calls[1].body as { data: { demand_lines: { commodity_code: string }[] } };
    expect(body.data.demand_lines.map((l) => l.commodity_code)).toEqual(["UREA", "POTASH"]);
  });
});
