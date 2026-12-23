import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setActor } from "../api";
import { groupSeries, shortRef, singleSourceRegions } from "../pages/Dashboard";
import { ChangesCard } from "../pages/DeploymentView";
import { DemandOutlookCard, TradeCheckCard } from "../pages/Intelligence";
import { CrossCheckDetail, canAccept } from "../pages/Quarantine";
import Sources from "../pages/Sources";
import type { ConnectorStatus, CoverageRow, DemandOutlookResponse, Observation, TradeCheck } from "../types";
import { mockFetch, renderAt } from "./helpers";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const conn: ConnectorStatus = {
  key: "worldbank_pink_sheet", title: "World Bank Pink Sheet (monthly)", source: "World Bank Pink Sheet", source_id: "s1",
  url: "https://www.worldbank.org/en/research/commodity-markets", licence: "World Bank Terms of Use for Datasets: attribution",
  description: "International fertilizer benchmarks.", loads: "observations: UREA and POTASH", cadence_days: 30, params: {},
  last_run: { id: "run1", started_at: "2026-12-22T10:00:00Z", status: "completed", rows_total: 24, rows_accepted: 23, rows_quarantined: 1 },
};
const cov: CoverageRow[] = [
  { commodity: "UREA", region: "ON", metric: "price", source: "Sample price file", other_sources: ["World Bank Pink Sheet"], coverage: "multi-source" },
  { commodity: "AMMONIA", region: "SK", metric: "price", source: "Sample price file", other_sources: [], coverage: "single-source" },
];

describe("sources and connectors (M6)", () => {
  it("shows licence and last run, and runs a connector in fixtures mode", async () => {
    setActor("analyst@sample.invalid");
    const calls = mockFetch({
      "GET /connectors": [conn], "GET /cross-check/coverage": { config_version: "x", series: cov },
      "POST /connectors/worldbank_pink_sheet/run": { connector: conn.key, source: conn.source, ingestion_run_id: "run2",
        rows_total: 0, rows_accepted: 0, rows_quarantined: 0, rows_skipped_unchanged: 24, mode: "fixtures" },
    });
    renderAt("/sources", "/sources", <Sources />);
    expect(await screen.findByText("World Bank Pink Sheet (monthly)")).toBeInTheDocument();
    expect(screen.getByText(/Terms of Use for Datasets/)).toBeInTheDocument();
    expect(screen.getByText("1 quarantined")).toBeInTheDocument();
    expect(await screen.findByText("single-source")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("worldbank_pink_sheet mode"), "fixtures");
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(await screen.findByText(/24 unchanged rows skipped/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ mode: "fixtures", params: {} });
  });

  it("labels single-source regions per metric", () => {
    expect([...singleSourceRegions(cov, "price")]).toEqual(["SK"]);
    expect(singleSourceRegions(cov, "volume").size).toBe(0);
  });
});

describe("second-source quarantine", () => {
  const obs = { id: "o1", issues: [{ code: "source_disagreement", severity: "error", message: "Moved +97%" }],
    cross_check: { version: "v", status: "disagrees", basis: "move", band: 20, unit: "pts", diff: 95, enforced: true,
      compared_with: [{ source: "Sample price file", region: "SK", from: "2026-10-31", to: "2026-11-30", move_pct: 2.1,
        observation_id: "x1" }] } } as unknown as Observation;
  it("can be accepted by a reviewer and shows what it was compared with", () => {
    expect(canAccept(obs)).toBe(true);
    render(<MemoryRouter><CrossCheckDetail cc={obs.cross_check!} /></MemoryRouter>);
    expect(screen.getByText(/band ±20 pts/)).toBeInTheDocument();
    expect(screen.getByText(/Sample price file SK moved \+2.1%/)).toBeInTheDocument();
  });
});

describe("demand and trade (C19, C20)", () => {
  it("shows an outlook per province", async () => {
    const out: DemandOutlookResponse = { client_id: "cl-1", deployment_version: 2, regions: ["ON", "SK", "AB"], outlooks: [{
      commodity: "UREA", method_version: "1.0", regions: {
        ON: { direction: "down", confidence: 0.8, signals_agree: true, citations: ["observation:a"], signals: [
          { signal: "official_trend", pct: -3.9, score: -1, label: "x" }, { signal: "client_sales", pct: -10, score: -1, label: "y" }] },
        SK: { direction: "flat", confidence: 0.6, signals_agree: false, citations: [], signals: [
          { signal: "client_sales", pct: 12, score: 1, label: "y" }] },
        AB: { direction: "unknown", confidence: 0, signals: [], note: "No demand signals for this region" },
      } }] };
    mockFetch({ "GET /clients/cl-1/demand-outlook": out });
    renderAt("/c", "/c", <DemandOutlookCard clientId="cl-1" />);
    expect(await screen.findByText("down")).toBeInTheDocument();
    expect(screen.getByText(/StatCan shipments -3.9% · Your sales -10%/)).toBeInTheDocument();
    expect(screen.getByText(/signals disagree/)).toBeInTheDocument();
    expect(screen.getByText("No demand signals for this region")).toBeInTheDocument();
  });

  it("shows HS checks, duty and freight quotes, and uploads a rate sheet", async () => {
    setActor("analyst@sample.invalid");
    const tc: TradeCheck = { client_id: "cl-1", tariff: { dataset: "Canada Customs Tariff 2026, Chapter 31", url: "https://cbsa.invalid", as_of: "2026-12-22", verified: "" },
      lines: [{ commodity: "UREA", hs: { hs_code: "310210", tariff_item: "3102.10.00", status: "ok", message: "3102.10.00 fits", suggested: null },
        duty: [{ origin: "QA", rate_pct: 0, basis: "MFN Free", verified: true, tariff_item: "3102.10.00" }] }],
      lanes: [{ origin: "QA", destination: "Hamilton DC", rate: null, fallback: "illustrative lane table" }] };
    const calls = mockFetch({ "GET /clients/cl-1/trade-check": tc,
      "POST /clients/cl-1/freight-rates": { upload_id: "u1", rows: 2, loaded: 1, errors: [{ row: 2, error: "unknown currency 'XXX'" }] } });
    renderAt("/c", "/c", <TradeCheckCard clientId="cl-1" />);
    expect(await screen.findByText("3102.10.00 fits")).toBeInTheDocument();
    expect(screen.getByText("QA: 0%")).toBeInTheDocument();
    expect(screen.getByText(/no quote: illustrative lane table/)).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Upload freight rates CSV"), new File(["a,b"], "rates.csv", { type: "text/csv" }));
    expect(await screen.findByText(/1 of 2 rows loaded; skipped row 2/)).toBeInTheDocument();
    await waitFor(() => expect(calls.filter((c) => c.url === "/clients/cl-1/trade-check").length).toBe(2));
  });
});

describe("re-mapping", () => {
  it("lists what a new ruleset adds, with reasons", () => {
    render(<ChangesCard changes={{ compared_with: { deployment_id: "d1", version: 1, ruleset_version: "2026.12-m1.1" }, ruleset_changed: true,
      added: [{ id: "C21", name: "Second-source price cross-check", reason: "Price-sensitive buying should not rest on a single price source", rule: "R21" }],
      removed: [], tier_changed: [] }} />);
    expect(screen.getByText("Changes from approved v1")).toBeInTheDocument();
    expect(screen.getByText(/Price-sensitive buying should not rest/)).toBeInTheDocument();
    expect(screen.getByText(/keeps running unchanged/)).toBeInTheDocument();
  });
});

describe("dashboard charts never mix bases", () => {
  const pt = (label: string) => ({ x: new Date("2026-11-30"), y: 1, id: "o", label });
  it("puts the international USD benchmark in its own labelled chart", () => {
    const g = groupSeries([
      { name: "AB", points: [pt("CAD/t")] }, { name: "INTL", points: [pt("USD/t")] }, { name: "ON", points: [pt("CAD/t")] },
    ]);
    expect(g.map((x) => x.series.map((s) => s.name))).toEqual([["AB", "ON"], ["INTL"]]);
    expect(g[0].title).toBeNull();
    expect(g[1].title).toMatch(/^International benchmark \(USD\/t\)/);
  });
  it("shortens source URLs in the runs table", () => {
    expect(shortRef("https://thedocs.worldbank.org/en/doc/abc/related/CMO-Historical-Data-Monthly.xlsx"))
      .toBe("thedocs.worldbank.org · CMO-Historical-Data-Monthly.xlsx");
    expect(shortRef("prices_sample.csv")).toBe("prices_sample.csv");
  });
});
