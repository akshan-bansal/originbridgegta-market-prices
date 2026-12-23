"""Capability mapper: demand profile -> client deployment (SCOPE.md section 4).

Deterministic and rule-based. The Phase 2 LLM reviewer will propose changes
on top of this output; it never replaces it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from iaes.mapping import signals as sig
from iaes.mapping.capabilities import AGENT_CAPS, LIBRARY
from iaes.mapping.profile import DemandProfileData
from iaes.mapping.rules import RULES, RULESET_VERSION, TIER_ORDER, Rule


@dataclass
class MappingResult:
    ruleset_version: str
    signals: dict[str, dict]
    capabilities: list[dict[str, Any]]
    excluded: list[dict[str, Any]]
    approval_rules: dict[str, Any]
    client_summary: str
    warnings: list[str] = field(default_factory=list)


def _cap_tier(default: str, max_tier: str) -> str:
    if default == "core":
        return "core"
    return default if TIER_ORDER[default] <= TIER_ORDER[max_tier] else max_tier


def _config(cap_id: str, p: DemandProfileData) -> dict[str, Any]:
    codes = [line.commodity_code for line in p.demand_lines]
    g, c = p.geography, p.commercial
    currencies = sorted({*c.currencies, *(line.target_price.currency for line in p.demand_lines if line.target_price)})
    cfg: dict[str, Any] = {
        "C1": {"commodities": codes},
        "C2": {"commodities": codes, "regions": g.provinces, "currencies": currencies},
        "C4": {"commodities": codes, "regions": g.provinces},
        "C5": {"commodities": codes, "origins": g.origins, "excluded_origins": g.excluded_origins},
        "C6": {"commodities": codes},
        "C7": {"origins": g.origins, "certifications": p.compliance.certifications,
               "sanctions_restrictions": p.compliance.sanctions_restrictions},
        "C9": {"commodities": codes, "required_certifications": p.compliance.certifications},
        "C10": {"lines": [{"commodity": line.commodity_code, "frequency": line.order_frequency,
                           "annual_volume": line.annual_volume, "unit": line.unit} for line in p.demand_lines]},
        "C11": {"origins": g.origins, "destinations": g.destinations, "currencies": currencies,
                "incoterms": c.incoterms},
        "C12": {"commodities": codes, "regions": g.provinces, "threshold_pct": p.preferences.alert_threshold_pct,
                "cadence": "daily" if "monitor_market" in p.goals else "weekly"},
        "C13": {"commodities": codes, "side": "find_buyers" if p.company.role != "buyer" else "find_suppliers"},
        "C14": {"cadence": "daily" if "monitor_market" in p.goals else "weekly"},
        "C16": {"certifications": p.compliance.certifications},
        "C17": {"threshold_pct": p.preferences.alert_threshold_pct},
        "C19": {"commodities": codes, "regions": g.provinces},
        "C20": {"origins": g.origins, "destinations": g.destinations,
                "hs_codes": {line.commodity_code: line.hs_code for line in p.demand_lines if line.hs_code}},
        "C21": {"commodities": codes, "regions": g.provinces,
                "note": "Applies to each commodity/region that two or more sources cover; the rest are labelled "
                        "single-source"},
    }
    return cfg.get(cap_id, {})


def _rule_fires(rule: Rule, s: dict[str, sig.Signal]) -> tuple[bool, list[str]]:
    if not all(s[name].value for name in rule.all_of):
        return False, [n for n in rule.all_of if not s[n].value]
    if rule.any_of and not any(s[name].value for name in rule.any_of):
        return False, list(rule.any_of)
    return True, [n for n in (*rule.all_of, *rule.any_of) if s[n].value]


def map_profile(p: DemandProfileData) -> MappingResult:
    s = sig.derive(p)
    max_tier = p.preferences.max_tier
    operate_ok = s["operate_allowed"].value and s["approvers_named"].value
    enabled: dict[str, dict[str, Any]] = {}
    excluded: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    def enable(cap_id: str, tier: str, reason: str, triggered_by: list[str], rule_id: str | None) -> None:
        cap = LIBRARY[cap_id]
        enabled[cap_id] = {
            "id": cap_id, "name": cap.name, "phase": cap.phase, "tier": tier, "reason": reason,
            "rule": rule_id, "triggered_by": {n: s[n].evidence for n in triggered_by if n in s},
            "config": _config(cap_id, p), "status": "built" if cap.built else "planned",
        }
        excluded.pop(cap_id, None)
        for dep in cap.requires:
            if dep not in enabled:
                enable(dep, _cap_tier("advise", max_tier), f"Required by {cap_id} ({cap.name})", [], None)

    for rule in RULES:
        fired, names = _rule_fires(rule, s)
        if fired and rule.needs_enabled and not any(c in enabled for c in rule.needs_enabled):
            excluded[rule.capability] = {"id": rule.capability, "name": LIBRARY[rule.capability].name,
                                         "reason": f"Needs one of {', '.join(rule.needs_enabled)} enabled first"}
            continue
        if fired and rule.requires_operate and not operate_ok:
            why = ("client has not allowed the operate tier" if not s["operate_allowed"].value
                   else "no external-communications approvers are named")
            excluded[rule.capability] = {"id": rule.capability, "name": LIBRARY[rule.capability].name,
                                         "reason": f"Would act externally but {why}"}
            continue
        if fired:
            enable(rule.capability, _cap_tier(rule.default_tier, max_tier), rule.reason, names, rule.id)
        elif rule.capability not in enabled:
            missing = "; ".join(f"{n}: {s[n].evidence}" for n in names)
            excluded[rule.capability] = {"id": rule.capability, "name": LIBRARY[rule.capability].name,
                                         "reason": f"Not triggered ({missing})"}

    if AGENT_CAPS & enabled.keys():
        enable("C8", "core", "Every agent output is independently reviewed and confidence-scored", [], None)
    else:
        excluded["C8"] = {"id": "C8", "name": LIBRARY["C8"].name, "reason": "No agents enabled"}

    if any(c["tier"] == "operate" for c in enabled.values()):
        enable("C18", "operate", "Operate-tier capabilities draft external actions that need a named approver",
               ["operate_allowed", "approvers_named"], None)
        enabled["C18"]["config"] = {"external_comms": p.authority.external_comms_approvers,
                                    "transactions": p.authority.transaction_approvers}
    else:
        excluded["C18"] = {"id": "C18", "name": LIBRARY["C18"].name,
                           "reason": "No operate-tier capability enabled, so nothing can act externally"}

    if max_tier == "operate" and not s["approvers_named"].value:
        warnings.append("Client asked for operate tier but named no approvers: operate capabilities were left off.")

    ordered = sorted(enabled.values(), key=lambda c: int(c["id"][1:]))
    excl = sorted(excluded.values(), key=lambda c: int(c["id"][1:]))
    approval_rules = {
        "external_comms": p.authority.external_comms_approvers,
        "transactions": p.authority.transaction_approvers,
        "spend_thresholds": [t.model_dump() for t in p.authority.spend_thresholds],
        "policy": "No external message or transaction leaves the system without a named approver.",
    }
    return MappingResult(RULESET_VERSION, sig.as_dict(s), ordered, excl, approval_rules,
                         _summary(p, ordered, excl), warnings)


def _summary(p: DemandProfileData, enabled: list[dict], excluded: list[dict]) -> str:
    codes = ", ".join(line.commodity_code for line in p.demand_lines)
    by_phase: dict[int, list[str]] = {}
    for c in enabled:
        by_phase.setdefault(c["phase"], []).append(f"{c['name']} ({c['tier']})")
    phase_names = {1: "Data foundation", 2: "Analysis agents", 3: "Procurement intelligence", 4: "Operations",
                   5: "Market and trade intelligence"}
    lines = [
        f"{p.company.name} is a {p.company.role} of {codes}. Based on the confirmed demand profile we will switch on "
        f"{len(enabled)} of {len(LIBRARY)} capabilities, at most at the '{p.preferences.max_tier}' tier.",
    ]
    for phase in sorted(by_phase):
        lines.append(f"- {phase_names[phase]}: {', '.join(by_phase[phase])}.")
    planned = [c["name"] for c in enabled if c["status"] == "planned"]
    if planned:
        lines.append(f"Available now: {len(enabled) - len(planned)} of these. The other {len(planned)} "
                     f"({', '.join(planned)}) arrive in later milestones.")
    if excluded:
        lines.append("Not switched on: " + "; ".join(f"{c['name']} ({c['reason']})" for c in excluded) + ".")
    lines.append("Nothing is sent to suppliers or buyers, and no transaction is made, without approval from a "
                 "named person at your company.")
    return "\n".join(lines)
