"""Demand profile: the structured result of client intake (SCOPE.md section 3)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal["buyer", "seller", "trader"]
Frequency = Literal["spot", "weekly", "monthly", "quarterly", "annual"]
Goal = Literal[
    "reduce_cost", "diversify_supply", "reduce_risk", "find_buyers", "find_suppliers", "monitor_market",
]
Tier = Literal["monitor", "advise", "operate"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Company(_Strict):
    name: str
    industry: str | None = None
    role: Role = "buyer"
    hq_country: str | None = Field(None, min_length=2, max_length=2, description="ISO 3166-1 alpha-2")
    operating_regions: list[str] = []
    size: str | None = None

    @field_validator("hq_country")
    @classmethod
    def _upper(cls, v: str | None) -> str | None:
        return v.upper() if v else v


class PriceBand(_Strict):
    min: float | None = None
    max: float | None = None
    currency: str
    unit: str = "t"


class DemandLine(_Strict):
    commodity_code: str
    commodity_name: str | None = None
    spec: str | None = None
    hs_code: str | None = None
    annual_volume: float | None = None
    unit: str = "t"
    order_frequency: Frequency | None = None
    target_price: PriceBand | None = None

    @field_validator("commodity_code")
    @classmethod
    def _code(cls, v: str) -> str:
        return v.strip().upper()


class Geography(_Strict):
    origins: list[str] = Field([], description="Preferred origin countries (ISO alpha-2)")
    excluded_origins: list[str] = []
    destinations: list[str] = Field([], description="Ports / warehouses / cities")
    destination_country: str | None = None
    provinces: list[str] = Field([], description="Provinces/regions of interest, e.g. ON, SK")

    @field_validator("origins", "excluded_origins", "provinces")
    @classmethod
    def _upper_list(cls, v: list[str]) -> list[str]:
        return [x.strip().upper() for x in v]


class Commercial(_Strict):
    incoterms: list[str] = []
    payment_terms: str | None = None
    contract_type: Literal["spot", "term", "mixed"] | None = None
    currencies: list[str] = []


class Compliance(_Strict):
    certifications: list[str] = []
    sanctions_restrictions: list[str] = []
    esg_requirements: list[str] = []
    regulated_goods: bool = False


class CurrentState(_Strict):
    existing_suppliers: list[str] = []
    current_landed_cost: PriceBand | None = None
    pain_points: list[str] = []


class SpendThreshold(_Strict):
    over: float
    currency: str
    approvers: list[str]


class Authority(_Strict):
    external_comms_approvers: list[str] = []
    transaction_approvers: list[str] = []
    spend_thresholds: list[SpendThreshold] = []


class Preferences(_Strict):
    max_tier: Tier = "advise"
    alert_threshold_pct: float = Field(5.0, gt=0, le=100)


class DemandProfileData(_Strict):
    company: Company
    demand_lines: list[DemandLine] = Field(..., min_length=1)
    geography: Geography = Geography()
    commercial: Commercial = Commercial()
    compliance: Compliance = Compliance()
    current_state: CurrentState = CurrentState()
    goals: list[Goal] = []
    authority: Authority = Authority()
    preferences: Preferences = Preferences()


class FieldProvenance(_Strict):
    source: str = Field(..., description="form | document:<name>#p<page> | interview | agent:<name>")
    confidence: float = Field(1.0, ge=0, le=1)
    confirmed_by: str | None = None


def find_gaps(p: DemandProfileData, provenance: dict[str, dict] | None = None) -> list[dict[str, object]]:
    """Questions to send back to the client before the profile can be confirmed or mapped well."""
    gaps: list[dict[str, object]] = []

    def gap(path: str, question: str, blocking: bool = False) -> None:
        gaps.append({"field": path, "question": question, "blocking": blocking})

    if not p.company.hq_country:
        gap("company.hq_country", "Which country is the company headquartered in?", True)
    for i, line in enumerate(p.demand_lines):
        if line.annual_volume is None:
            gap(f"demand_lines[{i}].annual_volume", f"What annual volume of {line.commodity_code} do you buy/sell?")
        if line.order_frequency is None:
            gap(f"demand_lines[{i}].order_frequency", f"How often do you order {line.commodity_code}?")
    if p.company.role == "buyer" and not p.geography.origins and not p.current_state.existing_suppliers:
        gap("geography.origins", "Where do you source from today (countries or suppliers)?")
    if not p.goals:
        gap("goals", "What are the goals: reduce cost, diversify supply, reduce risk, find buyers, monitor the market?", True)
    if p.preferences.max_tier == "operate" and not p.authority.external_comms_approvers:
        gap("authority.external_comms_approvers",
            "Operate tier needs named approvers for external communications. Who are they?", True)
    # Every value extracted by an agent from a document must be confirmed by a person (SCOPE.md section 2).
    for path, prov in (provenance or {}).items():
        if prov.get("confirmed_by"):
            continue
        if prov.get("confidence", 1.0) < 0.8:
            gap(path, f"Low-confidence extracted value (from {prov.get('source')}); please confirm.", True)
        elif str(prov.get("source", "")).startswith(("document:", "agent:")):
            gap(path, f"Extracted from {prov.get('source')}; please confirm.", True)
    return gaps
