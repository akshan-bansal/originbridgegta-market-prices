"""Phase 3: supplier dossiers, RFQs and quote comparison, landed cost, price monitoring, matching, FX."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from iaes.api.deps import ActorDep, SessionDep, get_or_404
from iaes.data.models import (
    FxRate,
    LandedCostScenario,
    MonitorEvent,
    MonitorRule,
    Rfq,
    RfqQuote,
    Supplier,
    SupplierDossier,
)
from iaes.procurement import common as C
from iaes.procurement import dossier as D
from iaes.procurement import landed as L
from iaes.procurement import matching as M
from iaes.procurement import monitoring as MON
from iaes.procurement import rfq as R

router = APIRouter(tags=["procurement"])
T = TypeVar("T")


def guard(fn: Callable[[], T]) -> T:
    """Map domain errors to HTTP: 409 for a request the current state can't serve, 404, 422 for bad input."""
    try:
        return fn()
    except C.ProcurementError as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class ORM(BaseModel):
    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- FX


class FxIn(BaseModel):
    base: str = Field(min_length=3, max_length=3)
    quote: str = Field(min_length=3, max_length=3)
    rate: float = Field(gt=0)
    as_of: datetime
    source: str = Field(min_length=1, max_length=200)


class FxOut(ORM):
    id: str
    base: str
    quote: str
    rate: float
    as_of: datetime
    source: str
    created_by: str


@router.get("/fx", response_model=list[FxOut])
def list_fx(session: SessionDep):
    return session.execute(select(FxRate).order_by(FxRate.base, FxRate.quote, FxRate.as_of.desc())).scalars().all()


@router.put("/fx", response_model=FxOut)
def put_fx(body: FxIn, session: SessionDep, actor: ActorDep):
    as_of = body.as_of if body.as_of.tzinfo else body.as_of.replace(tzinfo=UTC)
    return guard(lambda: C.set_fx(session, body.base, body.quote, body.rate, as_of, source=body.source, actor=actor))


@router.post("/fx/load-reference", response_model=list[FxOut])
def load_fx(session: SessionDep, actor: ActorDep):
    return C.load_reference_fx(session, actor)


# --------------------------------------------------------------------------- matching (C13)


@router.get("/clients/{client_id}/matches")
def get_matches(client_id: str, session: SessionDep, commodity: str = Query(...)):
    return guard(lambda: M.matches(session, client_id, commodity))


# --------------------------------------------------------------------------- dossiers (C9)


class DossierIn(BaseModel):
    supplier_id: str


class DossierOut(ORM):
    id: str
    client_id: str
    supplier_id: str
    version: int
    recommendation: str
    content: dict[str, Any]
    created_by: str
    created_at: datetime


class DossierSummary(ORM):
    id: str
    supplier_id: str
    version: int
    recommendation: str
    created_by: str
    created_at: datetime
    supplier_name: str | None = None
    risk: str | None = None


@router.post("/clients/{client_id}/dossiers", response_model=DossierOut, status_code=201)
def create_dossier(client_id: str, body: DossierIn, session: SessionDep, actor: ActorDep):
    return guard(lambda: D.build(session, client_id, body.supplier_id, actor))


@router.get("/clients/{client_id}/dossiers", response_model=list[DossierSummary])
def list_dossiers(client_id: str, session: SessionDep):
    rows = session.execute(select(SupplierDossier).where(SupplierDossier.client_id == client_id)
                           .order_by(SupplierDossier.created_at.desc())).scalars().all()
    return [DossierSummary(id=d.id, supplier_id=d.supplier_id, version=d.version, recommendation=d.recommendation,
                           created_by=d.created_by, created_at=d.created_at,
                           supplier_name=d.content["supplier"]["legal_name"], risk=d.content["risk"]["level"])
            for d in rows]


@router.get("/dossiers/{dossier_id}", response_model=DossierOut)
def get_dossier(dossier_id: str, session: SessionDep):
    return get_or_404(session, SupplierDossier, dossier_id)


# --------------------------------------------------------------------------- RFQs (C10)


class RfqIn(BaseModel):
    commodity: str
    quantity: float | None = Field(None, gt=0)
    destination: str | None = None
    incoterms: list[str] | None = None
    delivery_start: datetime | None = None
    delivery_end: datetime | None = None
    response_due: datetime | None = None
    supplier_ids: list[str] | None = None


class QuoteIn(BaseModel):
    supplier_id: str
    price: float = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    unit: str = "t"
    incoterm: str = Field(min_length=3, max_length=3)
    origin_country: str | None = Field(None, min_length=2, max_length=2)
    named_place: str | None = None
    quantity: float | None = Field(None, gt=0)
    payment_days: int | None = Field(None, ge=0, le=365)
    lead_time_days: int | None = Field(None, ge=0, le=365)
    valid_until: datetime | None = None
    freight_per_t: float | None = Field(None, ge=0)
    notes: str | None = None
    source: str = Field(min_length=1, max_length=200, description="Where the quote came from (email, offer sheet...)")


class QuoteOut(ORM):
    id: str
    rfq_id: str
    supplier_id: str
    price: float
    currency: str
    unit: str
    incoterm: str
    origin_country: str
    named_place: str | None
    quantity: float | None
    payment_days: int | None
    lead_time_days: int | None
    valid_until: datetime | None
    freight_per_t: float | None
    notes: str | None
    source: str
    entered_by: str
    created_at: datetime


class RfqOut(ORM):
    id: str
    client_id: str
    profile_id: str
    reference: str
    commodity_code: str
    spec: str | None
    hs_code: str | None
    quantity: float
    unit: str
    destination: str
    incoterms: list[str]
    currency: str
    payment_terms: str | None
    delivery_start: datetime | None
    delivery_end: datetime | None
    response_due: datetime | None
    required_certifications: list[str]
    invited_supplier_ids: list[str]
    document: str
    status: str
    created_by: str
    created_at: datetime


class RfqDetail(RfqOut):
    quotes: list[QuoteOut] = []
    suppliers: dict[str, str] = {}
    comparisons: list[str] = []


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


@router.post("/clients/{client_id}/rfqs", response_model=RfqOut, status_code=201)
def create_rfq(client_id: str, body: RfqIn, session: SessionDep, actor: ActorDep):
    return guard(lambda: R.create(session, client_id, commodity=body.commodity, actor=actor, quantity=body.quantity,
                                  destination=body.destination, incoterms=body.incoterms,
                                  delivery_start=_aware(body.delivery_start), delivery_end=_aware(body.delivery_end),
                                  response_due=_aware(body.response_due), supplier_ids=body.supplier_ids))


@router.get("/clients/{client_id}/rfqs", response_model=list[RfqOut])
def list_rfqs(client_id: str, session: SessionDep):
    return session.execute(select(Rfq).where(Rfq.client_id == client_id).order_by(Rfq.created_at.desc())).scalars().all()


@router.get("/rfqs/{rfq_id}", response_model=RfqDetail)
def get_rfq(rfq_id: str, session: SessionDep):
    rfq = get_or_404(session, Rfq, rfq_id)
    quotes = R.quotes(session, rfq.id)
    ids = set(rfq.invited_supplier_ids) | {q.supplier_id for q in quotes}
    names = {s.id: s.legal_name for s in session.execute(select(Supplier).where(Supplier.id.in_(ids))).scalars()}
    comps = session.execute(select(LandedCostScenario.id).where(LandedCostScenario.rfq_id == rfq.id)
                            .order_by(LandedCostScenario.created_at.desc())).scalars().all()
    return RfqDetail.model_validate(rfq).model_copy(update={
        "quotes": [QuoteOut.model_validate(q) for q in quotes], "suppliers": names, "comparisons": list(comps)})


@router.post("/rfqs/{rfq_id}/quotes", response_model=QuoteOut, status_code=201)
def add_quote(rfq_id: str, body: QuoteIn, session: SessionDep, actor: ActorDep):
    rfq = get_or_404(session, Rfq, rfq_id)
    fields = body.model_dump()
    fields["valid_until"] = _aware(body.valid_until)
    return guard(lambda: R.add_quote(session, rfq, actor=actor, **fields))


# --------------------------------------------------------------------------- landed cost (C11)


class ScenarioOut(ORM):
    id: str
    client_id: str
    kind: str
    rfq_id: str | None
    name: str
    commodity_code: str
    destination: str
    currency: str
    assumptions: dict[str, Any]
    rows: list[dict[str, Any]]
    summary: dict[str, Any]
    created_by: str
    created_at: datetime


class ScenarioSummary(ORM):
    id: str
    kind: str
    rfq_id: str | None
    name: str
    commodity_code: str
    destination: str
    currency: str
    summary: dict[str, Any]
    created_by: str
    created_at: datetime


class OptionIn(BaseModel):
    label: str | None = None
    supplier_id: str | None = None
    origin: str | None = Field(None, min_length=2, max_length=2)
    price: float = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    unit: str = "t"
    incoterm: str = Field(min_length=3, max_length=3)
    payment_days: int | None = Field(None, ge=0, le=365)
    freight_per_t: float | None = Field(None, ge=0)
    overrides: dict[Literal["freight_per_t", "insurance_pct", "duty_pct", "port_fees_per_t", "inland_per_t",
                            "cost_of_capital_pct"], float] = {}


class ScenarioIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    commodity: str
    destination: str
    options: list[OptionIn] = Field(min_length=1, max_length=20)


@router.post("/rfqs/{rfq_id}/comparison", response_model=ScenarioOut, status_code=201)
def compare_rfq(rfq_id: str, session: SessionDep, actor: ActorDep):
    rfq = get_or_404(session, Rfq, rfq_id)
    return guard(lambda: R.compare(session, rfq, actor))


@router.post("/clients/{client_id}/landed-cost", response_model=ScenarioOut, status_code=201)
def create_scenario(client_id: str, body: ScenarioIn, session: SessionDep, actor: ActorDep):
    for o in body.options:
        if not o.origin and not o.supplier_id:
            raise HTTPException(422, "Each option needs an origin or a supplier")
    return guard(lambda: L.custom_scenario(session, client_id=client_id, name=body.name, commodity=body.commodity,
                                           destination=body.destination,
                                           options=[o.model_dump() for o in body.options], actor=actor))


@router.get("/clients/{client_id}/landed-cost", response_model=list[ScenarioSummary])
def list_scenarios(client_id: str, session: SessionDep):
    return session.execute(select(LandedCostScenario).where(LandedCostScenario.client_id == client_id)
                           .order_by(LandedCostScenario.created_at.desc())).scalars().all()


@router.get("/landed-cost/{scenario_id}", response_model=ScenarioOut)
def get_scenario(scenario_id: str, session: SessionDep):
    return get_or_404(session, LandedCostScenario, scenario_id)


@router.get("/freight-lanes")
def freight_lanes():
    return C.reference("lanes")


# --------------------------------------------------------------------------- monitoring (C12)


class RuleOut(ORM):
    id: str
    client_id: str
    commodity_code: str
    region: str
    kind: str
    threshold: float
    currency: str | None
    window_days: int
    active: bool
    origin: str
    created_by: str
    description: str = ""


class RulePatch(BaseModel):
    threshold: float | None = Field(None, gt=0)
    active: bool | None = None


class EventOut(ORM):
    id: str
    rule_id: str
    client_id: str
    observation_id: str
    baseline_observation_id: str | None
    value: float
    baseline_value: float | None
    change_pct: float | None
    message: str
    status: str
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    created_at: datetime


class EventDecision(BaseModel):
    decision: Literal["acknowledge", "dismiss"]
    note: str | None = None


def _rule_out(r: MonitorRule) -> RuleOut:
    return RuleOut.model_validate(r).model_copy(update={"description": MON.describe(r)})


@router.get("/clients/{client_id}/monitor-rules", response_model=list[RuleOut])
def list_rules(client_id: str, session: SessionDep):
    rules = session.execute(select(MonitorRule).where(MonitorRule.client_id == client_id)
                            .order_by(MonitorRule.commodity_code, MonitorRule.region, MonitorRule.kind)).scalars()
    return [_rule_out(r) for r in rules]


@router.post("/clients/{client_id}/monitors/provision")
def provision_rules(client_id: str, session: SessionDep, actor: ActorDep):
    dep = guard(lambda: C.require_capability(session, client_id, "C12"))
    return MON.provision_rules(session, dep, actor)


@router.patch("/monitor-rules/{rule_id}", response_model=RuleOut)
def patch_rule(rule_id: str, body: RulePatch, session: SessionDep, actor: ActorDep):
    rule = get_or_404(session, MonitorRule, rule_id)
    return _rule_out(guard(lambda: MON.set_rule(session, rule, actor=actor, threshold=body.threshold,
                                                active=body.active)))


@router.post("/clients/{client_id}/monitors/evaluate", response_model=list[EventOut])
def evaluate(client_id: str, session: SessionDep, actor: ActorDep):  # noqa: ARG001 - actor required for writes
    return guard(lambda: MON.evaluate(session, client_id))


@router.get("/clients/{client_id}/monitor-events", response_model=list[EventOut])
def list_events(client_id: str, session: SessionDep, status: str | None = None):
    stmt = select(MonitorEvent).where(MonitorEvent.client_id == client_id)
    if status:
        stmt = stmt.where(MonitorEvent.status == status)
    return session.execute(stmt.order_by(MonitorEvent.created_at.desc())).scalars().all()


@router.post("/monitor-events/{event_id}/decision", response_model=EventOut)
def decide_event(event_id: str, body: EventDecision, session: SessionDep, actor: ActorDep):
    ev = get_or_404(session, MonitorEvent, event_id)
    return guard(lambda: MON.decide(session, ev, decision=body.decision, actor=actor, note=body.note))


@router.get("/rfq-quotes/{quote_id}", response_model=QuoteOut)
def get_quote(quote_id: str, session: SessionDep):
    return get_or_404(session, RfqQuote, quote_id)
