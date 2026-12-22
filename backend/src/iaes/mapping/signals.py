"""Derive mapping signals from a demand profile. Each signal carries the evidence behind it."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from iaes.mapping.profile import DemandProfileData

RECURRING = {"weekly", "monthly", "quarterly"}


@dataclass
class Signal:
    value: bool
    evidence: str


def derive(p: DemandProfileData) -> dict[str, Signal]:
    s: dict[str, Signal] = {}
    hq = p.company.hq_country
    codes = ", ".join(line.commodity_code for line in p.demand_lines)

    s["has_demand_lines"] = Signal(bool(p.demand_lines), f"{len(p.demand_lines)} demand line(s): {codes}")

    foreign = [o for o in p.geography.origins if hq and o != hq]
    dest_foreign = bool(p.geography.destination_country and hq and p.geography.destination_country.upper() != hq)
    s["cross_border"] = Signal(
        bool(foreign) or dest_foreign,
        f"origins outside {hq}: {', '.join(foreign)}" if foreign
        else ("destination outside HQ country" if dest_foreign else "no foreign origins or destinations listed"),
    )
    s["multi_origin"] = Signal(len(p.geography.origins) >= 2, f"{len(p.geography.origins)} origin(s) listed")

    targets = [line.commodity_code for line in p.demand_lines if line.target_price]
    s["price_sensitive"] = Signal(
        "reduce_cost" in p.goals or bool(targets),
        "goal reduce_cost" if "reduce_cost" in p.goals
        else (f"target price set for {', '.join(targets)}" if targets else "no cost goal or target price"),
    )

    n_sup = len(p.current_state.existing_suppliers)
    s["few_suppliers"] = Signal(n_sup < 3, f"{n_sup} existing supplier(s)")
    s["sourcing_goal"] = Signal(
        bool({"diversify_supply", "find_suppliers", "reduce_risk"} & set(p.goals)),
        f"goals: {', '.join(p.goals) or 'none'}",
    )
    s["regional_exposure"] = Signal(bool(p.geography.provinces),
                                    f"provinces: {', '.join(p.geography.provinces) or 'none'}")
    rec = [line.commodity_code for line in p.demand_lines if line.order_frequency in RECURRING]
    s["recurring_orders"] = Signal(bool(rec), f"recurring orders for {', '.join(rec)}" if rec else "no recurring orders")
    s["term_contracts"] = Signal(p.commercial.contract_type in ("term", "mixed"),
                                 f"contract type: {p.commercial.contract_type or 'unspecified'}")
    s["cert_requirements"] = Signal(bool(p.compliance.certifications),
                                    f"certifications: {', '.join(p.compliance.certifications) or 'none'}")
    s["regulated"] = Signal(
        p.compliance.regulated_goods or bool(p.compliance.sanctions_restrictions),
        "regulated goods or sanctions restrictions declared" if (p.compliance.regulated_goods
                                                                 or p.compliance.sanctions_restrictions)
        else "none declared",
    )
    s["seller_side"] = Signal(p.company.role in ("seller", "trader") or "find_buyers" in p.goals,
                              f"role {p.company.role}" + (", goal find_buyers" if "find_buyers" in p.goals else ""))
    s["monitoring_goal"] = Signal("monitor_market" in p.goals, "goal monitor_market" if "monitor_market" in p.goals
                                  else "no explicit monitoring goal")
    s["approvers_named"] = Signal(bool(p.authority.external_comms_approvers),
                                  f"external comms approvers: {', '.join(p.authority.external_comms_approvers) or 'none'}")
    s["operate_allowed"] = Signal(p.preferences.max_tier == "operate", f"max tier: {p.preferences.max_tier}")
    return s


def as_dict(signals: dict[str, Signal]) -> dict[str, dict]:
    return {k: asdict(v) for k, v in signals.items()}
