"""The capability rule table: visible, versioned and explainable.

A rule fires when all `all_of` signals are true and, if `any_of` is given, at
least one of those is true too. `needs_enabled` lists capabilities of which at
least one must already be enabled (used by Phase 4 operations, which build on
Phase 3 outputs). Change RULESET_VERSION whenever a rule changes: every
deployment records the version that produced it.
"""

from __future__ import annotations

from dataclasses import dataclass

RULESET_VERSION = "2026.12-m6.1"

TIER_ORDER = {"core": -1, "monitor": 0, "advise": 1, "operate": 2}


@dataclass(frozen=True)
class Rule:
    id: str
    capability: str
    reason: str
    any_of: tuple[str, ...] = ()
    all_of: tuple[str, ...] = ()
    needs_enabled: tuple[str, ...] = ()
    default_tier: str = "advise"  # core | monitor | advise | operate
    requires_operate: bool = False  # sends/acts externally: needs operate tier + named approvers


RULES: tuple[Rule, ...] = (
    Rule("R1", "C1", "Every demand line needs commodity, supplier and source records", all_of=("has_demand_lines",),
         default_tier="core"),
    Rule("R2", "C2", "Price and volume data must be loaded and validated for each demand line",
         all_of=("has_demand_lines",), default_tier="core"),
    Rule("R3", "C3", "All numbers shown to the client must be traceable and every change audited",
         all_of=("has_demand_lines",), default_tier="core"),
    Rule("R4", "C4", "Each traded commodity needs market trend and driver analysis", all_of=("has_demand_lines",)),
    Rule("R5", "C5", "Thin supplier base or an explicit sourcing goal",
         any_of=("few_suppliers", "sourcing_goal")),
    Rule("R6", "C6", "Cost targets or term contracts need quantitative analysis",
         any_of=("price_sensitive", "term_contracts")),
    Rule("R7", "C7", "Cross-border flows, certification needs or regulated goods need compliance checks",
         any_of=("cross_border", "cert_requirements", "regulated")),
    Rule("R9", "C9", "New or additional suppliers must be qualified before use",
         any_of=("few_suppliers", "sourcing_goal")),
    Rule("R10", "C10", "Recurring or term purchasing benefits from structured RFQs",
         any_of=("recurring_orders", "term_contracts")),
    Rule("R11", "C11", "Imports or multiple origins make landed cost, not list price, the real comparison",
         any_of=("cross_border", "multi_origin")),
    Rule("R12", "C12", "Regional exposure, cost targets or a monitoring goal call for price monitoring",
         any_of=("regional_exposure", "price_sensitive", "monitoring_goal"), default_tier="monitor"),
    Rule("R13", "C13", "Selling/trading role or a sourcing goal needs counterpart matching",
         any_of=("seller_side", "sourcing_goal")),
    Rule("R14", "C14", "Monitoring is enabled and the client allows scheduled automated runs",
         all_of=("operate_allowed",), needs_enabled=("C12",), default_tier="operate", requires_operate=True),
    Rule("R15", "C15", "Supplier dossiers or RFQs generate follow-ups that can be drafted automatically",
         all_of=("operate_allowed",), needs_enabled=("C9", "C10"), default_tier="operate", requires_operate=True),
    Rule("R16", "C16", "Certification requirements mean supplier documents must be collected and checked",
         all_of=("cert_requirements", "operate_allowed"), default_tier="operate", requires_operate=True),
    Rule("R17", "C17", "Price monitoring or matching can raise conditional alerts and opportunities",
         needs_enabled=("C12", "C13"), default_tier="monitor"),
    Rule("R19", "C19", "Selling/trading, recurring orders or provincial exposure need a demand outlook",
         any_of=("seller_side", "recurring_orders", "regional_exposure")),
    Rule("R20", "C20", "Cross-border flows or several origins need HS, duty and freight checks (landed cost depends "
         "on them)", any_of=("cross_border", "multi_origin")),
    Rule("R21", "C21", "Price-sensitive buying or provincial monitoring should not rest on a single price source",
         any_of=("price_sensitive", "regional_exposure", "monitoring_goal"), default_tier="core"),
)

# C8 (independent review) and C18 (approval inbox) are not rule-driven: the mapper
# adds them whenever any agent, or any operate-tier capability, is enabled.
