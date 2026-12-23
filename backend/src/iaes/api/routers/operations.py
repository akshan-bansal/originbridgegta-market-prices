"""Phase 4: approval inbox, follow-ups, document collection, alerts, surveillance runs and outcomes.

There is no endpoint that sends anything. Approval records a named person's decision; delivery stays held.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from iaes.api.deps import ActorDep, SessionDep, get_or_404
from iaes.api.routers.procurement import guard
from iaes.data.models import (
    Alert,
    ClientDeployment,
    LandedCostScenario,
    OutboundAction,
    OutcomeBaseline,
    OutcomeSnapshot,
    Rfq,
    SupplierDocument,
    SurveillanceRun,
)
from iaes.operations import alerts as A
from iaes.operations import documents as DOC
from iaes.operations import followups as F
from iaes.operations import inbox as I
from iaes.operations import outcomes as O
from iaes.operations import surveillance as S

router = APIRouter(tags=["operations"])


class ORM(BaseModel):
    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- approval inbox (C18)


class ActionOut(ORM):
    id: str
    client_id: str
    kind: str
    capability_id: str
    purpose: str
    subject: str
    body: str
    recipients: list[str]
    related_type: str | None
    related_id: str | None
    supplier_id: str | None
    amount: float | None
    currency: str | None
    approver_group: str
    allowed_approvers: list[str]
    status: str
    delivery_status: str
    drafted_by: str
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    surveillance_run_id: str | None
    created_at: datetime


class Decision(BaseModel):
    decision: Literal["approve", "reject", "cancel"]
    note: str | None = None


@router.get("/inbox", response_model=list[ActionOut])
def inbox(session: SessionDep, status: str | None = "pending_approval", client_id: str | None = None):
    stmt = select(OutboundAction)
    if status:
        stmt = stmt.where(OutboundAction.status == status)
    if client_id:
        stmt = stmt.where(OutboundAction.client_id == client_id)
    return session.execute(stmt.order_by(OutboundAction.created_at.desc())).scalars().all()


@router.get("/outbound/{action_id}", response_model=ActionOut)
def get_action(action_id: str, session: SessionDep):
    return get_or_404(session, OutboundAction, action_id)


@router.post("/outbound/{action_id}/decision", response_model=ActionOut)
def decide_action(action_id: str, body: Decision, session: SessionDep, actor: ActorDep):
    act = get_or_404(session, OutboundAction, action_id)
    return guard(lambda: I.decide(session, act, decision=body.decision, actor=actor, note=body.note))


@router.post("/rfqs/{rfq_id}/dispatch", response_model=list[ActionOut], status_code=201)
def dispatch(rfq_id: str, session: SessionDep, actor: ActorDep):
    rfq = get_or_404(session, Rfq, rfq_id)
    return guard(lambda: I.dispatch_rfq(session, rfq, actor))


class PoIn(BaseModel):
    quote_id: str


@router.post("/landed-cost/{scenario_id}/purchase-order", response_model=ActionOut, status_code=201)
def purchase_order(scenario_id: str, body: PoIn, session: SessionDep, actor: ActorDep):
    sc = get_or_404(session, LandedCostScenario, scenario_id)
    return guard(lambda: I.draft_purchase_order(session, sc, body.quote_id, actor))


@router.post("/clients/{client_id}/followups/draft", response_model=list[ActionOut])
def draft_followups(client_id: str, session: SessionDep, actor: ActorDep):
    return guard(lambda: F.draft_all(session, client_id, actor))


# --------------------------------------------------------------------------- documents (C16)


class DocOut(ORM):
    id: str
    client_id: str
    supplier_id: str
    name: str
    status: str
    file_name: str | None
    file_sha256: str | None
    expires_at: datetime | None
    checks: list[dict[str, Any]]
    requested_action_id: str | None
    received_at: datetime | None
    verified_by: str | None
    note: str | None


class VerifyIn(BaseModel):
    accept: bool
    note: str | None = None


@router.get("/clients/{client_id}/documents", response_model=list[DocOut])
def list_documents(client_id: str, session: SessionDep, supplier_id: str | None = None):
    stmt = select(SupplierDocument).where(SupplierDocument.client_id == client_id)
    if supplier_id:
        stmt = stmt.where(SupplierDocument.supplier_id == supplier_id)
    return session.execute(stmt.order_by(SupplierDocument.supplier_id, SupplierDocument.name)).scalars().all()


@router.post("/clients/{client_id}/suppliers/{supplier_id}/documents/checklist", response_model=list[DocOut])
def make_checklist(client_id: str, supplier_id: str, session: SessionDep, actor: ActorDep):
    return guard(lambda: DOC.checklist(session, client_id, supplier_id, actor))


@router.post("/clients/{client_id}/suppliers/{supplier_id}/documents/request", response_model=ActionOut | None)
def request_documents(client_id: str, supplier_id: str, session: SessionDep, actor: ActorDep):
    return guard(lambda: DOC.draft_request(session, client_id, supplier_id, actor))


@router.post("/supplier-documents/{doc_id}/receive", response_model=DocOut)
async def receive_document(doc_id: str, session: SessionDep, actor: ActorDep, file: UploadFile = File(...),
                           expires_at: str | None = Form(None)):
    doc = get_or_404(session, SupplierDocument, doc_id)
    content = await file.read()
    exp = None
    if expires_at:
        try:
            exp = datetime.fromisoformat(expires_at)
        except ValueError as exc:
            raise HTTPException(422, "expires_at must be an ISO date") from exc
        exp = exp if exp.tzinfo else exp.replace(tzinfo=UTC)
    return guard(lambda: DOC.receive(session, doc, file_name=file.filename or "upload", content=content,
                                     actor=actor, expires_at=exp))


@router.post("/supplier-documents/{doc_id}/verify", response_model=DocOut)
def verify_document(doc_id: str, body: VerifyIn, session: SessionDep, actor: ActorDep):
    doc = get_or_404(session, SupplierDocument, doc_id)
    return guard(lambda: DOC.verify(session, doc, accept=body.accept, actor=actor, note=body.note))


# --------------------------------------------------------------------------- alerts (C17)


class AlertOut(ORM):
    id: str
    client_id: str
    kind: str
    rule: str
    commodity_code: str | None
    title: str
    body: str
    conditions: list[dict[str, Any]]
    value_estimate: float | None
    currency: str | None
    status: str
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    surveillance_run_id: str | None
    created_at: datetime


class AlertDecision(BaseModel):
    decision: Literal["act", "dismiss"]
    note: str | None = None


@router.get("/clients/{client_id}/alerts", response_model=list[AlertOut])
def list_alerts(client_id: str, session: SessionDep, status: str | None = None):
    stmt = select(Alert).where(Alert.client_id == client_id)
    if status:
        stmt = stmt.where(Alert.status == status)
    return session.execute(stmt.order_by(Alert.created_at.desc())).scalars().all()


@router.post("/clients/{client_id}/alerts/evaluate", response_model=list[AlertOut])
def evaluate_alerts(client_id: str, session: SessionDep, actor: ActorDep):  # noqa: ARG001
    return guard(lambda: A.evaluate(session, client_id))


@router.post("/alerts/{alert_id}/decision", response_model=AlertOut)
def decide_alert(alert_id: str, body: AlertDecision, session: SessionDep, actor: ActorDep):
    a = get_or_404(session, Alert, alert_id)
    return guard(lambda: A.decide(session, a, decision=body.decision, actor=actor, note=body.note))


# --------------------------------------------------------------------------- surveillance (C14)


class RunOut(ORM):
    id: str
    client_id: str
    deployment_id: str
    trigger: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    steps: list[dict[str, Any]]
    summary: dict[str, Any]
    error: str | None
    triggered_by: str


@router.post("/clients/{client_id}/surveillance/run", response_model=RunOut, status_code=201)
def run_now(client_id: str, session: SessionDep, actor: ActorDep):
    return guard(lambda: S.run(session, client_id, trigger="manual", actor=actor))


@router.get("/clients/{client_id}/surveillance-runs", response_model=list[RunOut])
def list_runs(client_id: str, session: SessionDep):
    return session.execute(select(SurveillanceRun).where(SurveillanceRun.client_id == client_id)
                           .order_by(SurveillanceRun.started_at.desc())).scalars().all()


@router.get("/surveillance/due")
def due(session: SessionDep):
    return [{"client_id": c, "last_scheduled_run": t} for c, t in S.due(session)]


@router.post("/surveillance/run-due", response_model=list[RunOut])
def run_due(session: SessionDep, actor: ActorDep):  # noqa: ARG001 - the scheduler normally calls S.run_due
    return S.run_due(session)


# --------------------------------------------------------------------------- outcomes


class BaselineIn(BaseModel):
    landed_cost: float = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    source: str = Field(min_length=1, max_length=300)


class BaselineOut(ORM):
    id: str
    client_id: str
    commodity_code: str
    landed_cost: float
    currency: str
    source: str
    set_by: str


class SnapshotOut(ORM):
    id: str
    deployment_id: str
    computed_at: datetime
    recorded_by: str
    report: dict[str, Any]


@router.get("/deployments/{deployment_id}/outcomes")
def outcomes_report(deployment_id: str, session: SessionDep):
    dep = get_or_404(session, ClientDeployment, deployment_id)
    if dep.status != "approved":
        raise HTTPException(409, "Outcomes are tracked for approved deployments")
    return O.report(session, dep)


@router.post("/deployments/{deployment_id}/outcomes/snapshot", response_model=SnapshotOut, status_code=201)
def record_outcomes(deployment_id: str, session: SessionDep, actor: ActorDep):
    dep = get_or_404(session, ClientDeployment, deployment_id)
    if dep.status != "approved":
        raise HTTPException(409, "Outcomes are tracked for approved deployments")
    return O.record(session, dep, actor)


@router.get("/deployments/{deployment_id}/outcomes/snapshots", response_model=list[SnapshotOut])
def list_snapshots(deployment_id: str, session: SessionDep):
    return session.execute(select(OutcomeSnapshot).where(OutcomeSnapshot.deployment_id == deployment_id)
                           .order_by(OutcomeSnapshot.computed_at.desc())).scalars().all()


@router.get("/clients/{client_id}/baselines", response_model=list[BaselineOut])
def list_baselines(client_id: str, session: SessionDep):
    return session.execute(select(OutcomeBaseline).where(OutcomeBaseline.client_id == client_id)).scalars().all()


@router.put("/clients/{client_id}/baselines/{commodity}", response_model=BaselineOut)
def put_baseline(client_id: str, commodity: str, body: BaselineIn, session: SessionDep, actor: ActorDep):
    return guard(lambda: O.set_baseline(session, client_id, commodity, body.landed_cost, body.currency, body.source,
                                        actor))
