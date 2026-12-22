import { render, screen } from "@testing-library/react";
import LineChart from "../components/LineChart";
import { seriesByRegion } from "../pages/Dashboard";
import { canAccept } from "../pages/Quarantine";
import { changedKeys } from "../pages/Audit";
import { flatten } from "../pages/ProfileReview";
import { obs } from "./fixtures";

describe("dashboard helpers", () => {
  it("groups accepted observations by region, ignoring quarantined ones", () => {
    const s = seriesByRegion([
      obs({ region: "SK", value: 580 }), obs({ region: "ON" }), obs({ region: "ON", observed_at: "2026-10-08T00:00:00Z", value: 610 }),
      obs({ region: "AB", status: "quarantined" }), obs({ region: "ON", metric: "volume" }),
    ]);
    expect(s.map((x) => [x.name, x.points.length])).toEqual([["ON", 2], ["SK", 1]]);
  });

  it("renders one clickable point per observation", () => {
    const s = seriesByRegion([obs({ region: "ON" }), obs({ region: "ON", observed_at: "2026-10-08T00:00:00Z", value: 610 })]);
    const { container } = render(<LineChart series={s} />);
    expect(container.querySelectorAll("circle")).toHaveLength(2);
    expect(screen.getByText("ON (2)")).toBeInTheDocument();
  });

  it("shows an empty state with no data", () => {
    render(<LineChart series={[]} />);
    expect(screen.getByText(/No accepted observations/)).toBeInTheDocument();
  });
});

describe("other helpers", () => {
  it("only lets reviewers accept overridable issues", () => {
    expect(canAccept(obs({ issues: [{ code: "outlier", message: "", severity: "error" }] }))).toBe(true);
    expect(canAccept(obs({ issues: [{ code: "missing_value", message: "", severity: "error" }] }))).toBe(false);
    expect(canAccept(obs({ issues: [{ code: "unit_assumed", message: "", severity: "warning" }, { code: "stale", message: "", severity: "error" }] }))).toBe(true);
  });

  it("diffs audit snapshots", () => {
    expect(changedKeys({ a: 1, b: [1] }, { a: 1, b: [2], c: 3 })).toEqual(["b", "c"]);
  });

  it("flattens profile data to provenance paths", () => {
    const rows = Object.fromEntries(flatten({ _note: "x", company: { name: "A" }, demand_lines: [{ annual_volume: 5 }], goals: ["a", "b"] }));
    expect(rows).toEqual({ "company.name": "A", "demand_lines[0].annual_volume": "5", goals: "a, b" });
  });
});
