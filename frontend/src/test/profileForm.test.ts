import sample from "../../../samples/sample_client_profile.json";
import { emptyForm, formErrors, fromProfile, localGaps, toProfile } from "../profileForm";
import type { DemandProfileData } from "../types";

const data = (sample as unknown as { data: DemandProfileData }).data;

describe("intake form mapping", () => {
  it("round-trips the sample client profile", () => {
    const out = toProfile(fromProfile(data));
    expect(out.company).toMatchObject({ name: data.company.name, role: "buyer", hq_country: "CA" });
    expect(out.demand_lines).toHaveLength(2);
    expect(out.demand_lines[0]).toMatchObject({ commodity_code: "UREA", annual_volume: 60000, order_frequency: "monthly" });
    expect(out.demand_lines[0].target_price).toMatchObject({ max: 620, currency: "CAD" });
    expect(out.geography?.origins).toEqual(["US", "QA"]);
    expect(out.goals).toEqual(["reduce_cost"]);
    expect(out.authority?.spend_thresholds?.[0]).toMatchObject({ over: 50000, approvers: ["cfo@sample.invalid"] });
    expect(out.preferences).toEqual({ max_tier: "operate", alert_threshold_pct: 5 });
    expect(formErrors(fromProfile(data))).toEqual([]);
    expect(localGaps(fromProfile(data))).toEqual([]);
  });

  it("validates required fields and numbers", () => {
    const f = emptyForm();
    f.lines[0].annual_volume = "lots";
    const errs = formErrors(f);
    expect(errs).toContain("Company name is required.");
    expect(errs.some((e) => e.includes("commodity code is required"))).toBe(true);
    expect(errs.some((e) => e.includes("annual volume must be a number"))).toBe(true);
  });

  it("shows unanswered questions as gaps, blocking ones flagged", () => {
    const f = emptyForm();
    f.name = "X";
    f.lines[0].commodity_code = "urea";
    f.max_tier = "operate";
    const gaps = localGaps(f);
    const blocking = gaps.filter((g) => g.blocking).map((g) => g.field);
    expect(blocking).toEqual(["company.hq_country", "goals", "authority.external_comms_approvers"]);
    expect(gaps.find((g) => g.field === "demand_lines[0].annual_volume")?.question).toContain("UREA");
    expect(toProfile(f).demand_lines[0]).toMatchObject({ commodity_code: "UREA", annual_volume: null, target_price: null });
  });
});
