// Intake form state <-> DemandProfileData. Lists are edited as comma-separated text.
import type { DemandLine, DemandProfileData, Goal, Role, Tier } from "./types";

export interface LineForm {
  commodity_code: string; commodity_name: string; spec: string; hs_code: string;
  annual_volume: string; unit: string; order_frequency: string;
  target_min: string; target_max: string; target_currency: string;
}

export interface ProfileForm {
  name: string; industry: string; role: Role; hq_country: string; operating_regions: string; size: string;
  lines: LineForm[];
  origins: string; excluded_origins: string; destinations: string; destination_country: string; provinces: string;
  incoterms: string; payment_terms: string; contract_type: string; currencies: string;
  certifications: string; sanctions_restrictions: string; esg_requirements: string; regulated_goods: boolean;
  existing_suppliers: string; pain_points: string;
  goals: Goal[];
  external_comms_approvers: string; transaction_approvers: string;
  spend_over: string; spend_currency: string; spend_approvers: string;
  max_tier: Tier; alert_threshold_pct: string;
}

export const emptyLine = (): LineForm => ({
  commodity_code: "", commodity_name: "", spec: "", hs_code: "", annual_volume: "", unit: "t",
  order_frequency: "", target_min: "", target_max: "", target_currency: "CAD",
});

export const emptyForm = (): ProfileForm => ({
  name: "", industry: "", role: "buyer", hq_country: "", operating_regions: "", size: "",
  lines: [emptyLine()],
  origins: "", excluded_origins: "", destinations: "", destination_country: "", provinces: "",
  incoterms: "", payment_terms: "", contract_type: "", currencies: "",
  certifications: "", sanctions_restrictions: "", esg_requirements: "", regulated_goods: false,
  existing_suppliers: "", pain_points: "", goals: [],
  external_comms_approvers: "", transaction_approvers: "",
  spend_over: "", spend_currency: "CAD", spend_approvers: "",
  max_tier: "advise", alert_threshold_pct: "5",
});

export const splitList = (s: string): string[] => s.split(",").map((x) => x.trim()).filter(Boolean);
const joinList = (xs: string[] | undefined | null): string => (xs ?? []).join(", ");
const num = (s: string): number | null => (s.trim() === "" ? null : Number(s));
const str = (s: string): string | null => (s.trim() === "" ? null : s.trim());

export function formErrors(f: ProfileForm): string[] {
  const errs: string[] = [];
  if (!f.name.trim()) errs.push("Company name is required.");
  if (f.hq_country && f.hq_country.trim().length !== 2) errs.push("HQ country must be a 2-letter code (e.g. CA).");
  if (f.lines.length === 0) errs.push("Add at least one demand line.");
  f.lines.forEach((l, i) => {
    if (!l.commodity_code.trim()) errs.push(`Demand line ${i + 1}: commodity code is required.`);
    for (const [k, v] of [["annual volume", l.annual_volume], ["target min", l.target_min], ["target max", l.target_max]]) {
      if (v.trim() && isNaN(Number(v))) errs.push(`Demand line ${i + 1}: ${k} must be a number.`);
    }
  });
  const t = Number(f.alert_threshold_pct);
  if (isNaN(t) || t <= 0 || t > 100) errs.push("Alert threshold must be between 0 and 100.");
  if (f.spend_over.trim() && isNaN(Number(f.spend_over))) errs.push("Spend threshold must be a number.");
  return errs;
}

export function toProfile(f: ProfileForm): DemandProfileData {
  const lines: DemandLine[] = f.lines.map((l) => {
    const hasTarget = l.target_min.trim() !== "" || l.target_max.trim() !== "";
    return {
      commodity_code: l.commodity_code.trim().toUpperCase(),
      commodity_name: str(l.commodity_name), spec: str(l.spec), hs_code: str(l.hs_code),
      annual_volume: num(l.annual_volume), unit: l.unit.trim() || "t",
      order_frequency: (str(l.order_frequency) as DemandLine["order_frequency"]) ?? null,
      target_price: hasTarget
        ? { min: num(l.target_min), max: num(l.target_max), currency: l.target_currency.trim().toUpperCase() || "CAD", unit: l.unit.trim() || "t" }
        : null,
    };
  });
  const spend = f.spend_over.trim()
    ? [{ over: Number(f.spend_over), currency: f.spend_currency.trim().toUpperCase() || "CAD", approvers: splitList(f.spend_approvers) }]
    : [];
  return {
    company: {
      name: f.name.trim(), industry: str(f.industry), role: f.role,
      hq_country: str(f.hq_country)?.toUpperCase() ?? null,
      operating_regions: splitList(f.operating_regions), size: str(f.size),
    },
    demand_lines: lines,
    geography: {
      origins: splitList(f.origins), excluded_origins: splitList(f.excluded_origins),
      destinations: splitList(f.destinations), destination_country: str(f.destination_country)?.toUpperCase() ?? null,
      provinces: splitList(f.provinces),
    },
    commercial: {
      incoterms: splitList(f.incoterms), payment_terms: str(f.payment_terms),
      contract_type: (str(f.contract_type) as "spot" | "term" | "mixed" | null),
      currencies: splitList(f.currencies).map((c) => c.toUpperCase()),
    },
    compliance: {
      certifications: splitList(f.certifications), sanctions_restrictions: splitList(f.sanctions_restrictions),
      esg_requirements: splitList(f.esg_requirements), regulated_goods: f.regulated_goods,
    },
    current_state: { existing_suppliers: splitList(f.existing_suppliers), pain_points: splitList(f.pain_points) },
    goals: f.goals,
    authority: {
      external_comms_approvers: splitList(f.external_comms_approvers),
      transaction_approvers: splitList(f.transaction_approvers),
      spend_thresholds: spend,
    },
    preferences: { max_tier: f.max_tier, alert_threshold_pct: Number(f.alert_threshold_pct) },
  };
}

export function fromProfile(p: DemandProfileData): ProfileForm {
  const s = p.authority?.spend_thresholds?.[0];
  return {
    name: p.company.name, industry: p.company.industry ?? "", role: p.company.role,
    hq_country: p.company.hq_country ?? "", operating_regions: joinList(p.company.operating_regions), size: p.company.size ?? "",
    lines: p.demand_lines.map((l) => ({
      commodity_code: l.commodity_code, commodity_name: l.commodity_name ?? "", spec: l.spec ?? "", hs_code: l.hs_code ?? "",
      annual_volume: l.annual_volume == null ? "" : String(l.annual_volume), unit: l.unit ?? "t",
      order_frequency: l.order_frequency ?? "",
      target_min: l.target_price?.min == null ? "" : String(l.target_price.min),
      target_max: l.target_price?.max == null ? "" : String(l.target_price.max),
      target_currency: l.target_price?.currency ?? "CAD",
    })),
    origins: joinList(p.geography?.origins), excluded_origins: joinList(p.geography?.excluded_origins),
    destinations: joinList(p.geography?.destinations), destination_country: p.geography?.destination_country ?? "",
    provinces: joinList(p.geography?.provinces),
    incoterms: joinList(p.commercial?.incoterms), payment_terms: p.commercial?.payment_terms ?? "",
    contract_type: p.commercial?.contract_type ?? "", currencies: joinList(p.commercial?.currencies),
    certifications: joinList(p.compliance?.certifications), sanctions_restrictions: joinList(p.compliance?.sanctions_restrictions),
    esg_requirements: joinList(p.compliance?.esg_requirements), regulated_goods: p.compliance?.regulated_goods ?? false,
    existing_suppliers: joinList(p.current_state?.existing_suppliers), pain_points: joinList(p.current_state?.pain_points),
    goals: p.goals ?? [],
    external_comms_approvers: joinList(p.authority?.external_comms_approvers),
    transaction_approvers: joinList(p.authority?.transaction_approvers),
    spend_over: s ? String(s.over) : "", spend_currency: s?.currency ?? "CAD", spend_approvers: joinList(s?.approvers),
    max_tier: p.preferences?.max_tier ?? "advise", alert_threshold_pct: String(p.preferences?.alert_threshold_pct ?? 5),
  };
}

/** Questions the form can already see are unanswered, mirroring the server's gap rules (the server is authoritative). */
export function localGaps(f: ProfileForm): { field: string; question: string; blocking: boolean }[] {
  const out: { field: string; question: string; blocking: boolean }[] = [];
  if (!f.hq_country.trim()) out.push({ field: "company.hq_country", question: "Which country is the company headquartered in?", blocking: true });
  f.lines.forEach((l, i) => {
    const code = l.commodity_code.trim().toUpperCase() || `line ${i + 1}`;
    if (!l.annual_volume.trim()) out.push({ field: `demand_lines[${i}].annual_volume`, question: `What annual volume of ${code} do you buy/sell?`, blocking: false });
    if (!l.order_frequency) out.push({ field: `demand_lines[${i}].order_frequency`, question: `How often do you order ${code}?`, blocking: false });
  });
  if (f.role === "buyer" && !f.origins.trim() && !f.existing_suppliers.trim())
    out.push({ field: "geography.origins", question: "Where do you source from today (countries or suppliers)?", blocking: false });
  if (f.goals.length === 0) out.push({ field: "goals", question: "What are the goals: reduce cost, diversify supply, reduce risk, find buyers, monitor the market?", blocking: true });
  if (f.max_tier === "operate" && !f.external_comms_approvers.trim())
    out.push({ field: "authority.external_comms_approvers", question: "Operate tier needs named approvers for external communications. Who are they?", blocking: true });
  return out;
}
