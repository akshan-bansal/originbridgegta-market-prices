"""Phase 2: agents, tasks, document intake, LLM mapping review, model usage and budgets."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from iaes.api.deps import ActorDep, SessionDep, get_or_404
from iaes.data import audit
from iaes.data.models import AgentTask, Client, ClientBudget, ClientDeployment, MappingSuggestion, ModelCall
from iaes.data.serialise import snapshot
from iaes.orchestrator import mapping_review as MR
from iaes.orchestrator import runner
from iaes.orchestrator.gateway import client_limit, client_spend, get_gateway, load_routes, month_start
from iaes.orchestrator.intake import document_input
from iaes.orchestrator.registry import all_specs

router = APIRouter(tags=["agents"])


class ORM(BaseModel):
    model_config = {"from_attributes": True}


class TaskIn(BaseModel):
    agent: str
    input: dict[str, Any] = {}
    idempotency_key: str | None = Field(None, max_length=120)


class TaskOut(ORM):
    id: str
    client_id: str | None
    agent: str
    capability_id: str | None
    status: str
    idempotency_key: str
    input: dict[str, Any]
    attempts: int
    max_attempts: int
    next_attempt_at: datetime | None
    last_error: str | None
    output: dict[str, Any] | None
    citations: list[dict[str, Any]]
    review: dict[str, Any] | None
    confidence: float | None
    confidence_breakdown: dict[str, Any] | None
    model: str | None
    prompt_hash: str | None
    created_by: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None


class ModelCallOut(ORM):
    id: str
    ts: datetime
    client_id: str | None
    task_id: str | None
    task_class: str
    provider: str
    model: str
    prompt_hash: str
    status: str
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: float
    latency_ms: int
    error: str | None


class TaskDetail(TaskOut):
    model_calls: list[ModelCallOut]


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = None


class SuggestionOut(ORM):
    id: str
    deployment_id: str
    task_id: str
    action: str
    capability_id: str
    tier: str | None
    justification: str
    confidence: float | None
    status: str
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    created_at: datetime


class SuggestionDecisionIn(BaseModel):
    decision: Literal["accept", "reject"]
    note: str | None = None


class BudgetIn(BaseModel):
    monthly_limit_usd: float = Field(..., ge=0)


def _task_or_409(fn, *a, **kw):  # noqa: ANN001, ANN202
    try:
        return fn(*a, **kw)
    except runner.TaskError as exc:
        raise HTTPException(409, str(exc)) from exc


def _detail(session, task: AgentTask) -> dict:  # noqa: ANN001
    return {**TaskOut.model_validate(task).model_dump(), "model_calls": runner.task_calls(session, task.id)}


# --------------------------------------------------------------------------- registry


@router.get("/agents")
def list_agents():
    return [{"name": s.name, "title": s.title, "description": s.description, "capability_id": s.capability_id,
             "task_class": s.task_class, "tools": list(s.tools), "input_schema": s.input_schema,
             "reviewed": s.reviewed, "version": s.version} for s in all_specs()]


@router.get("/clients/{client_id}/agents")
def client_agents(client_id: str, session: SessionDep):
    get_or_404(session, Client, client_id)
    out = []
    for s in all_specs():
        if not s.capability_id or s.capability_id == "C8":
            continue
        out.append({"name": s.name, "title": s.title, "description": s.description, "capability_id": s.capability_id,
                    "input_schema": s.input_schema,
                    "enabled": runner.capability_enabled(session, client_id, s.capability_id)})
    return out


@router.get("/model-routes")
def model_routes():
    return {"provider": get_gateway().provider.name, "routes": {k: vars(v) for k, v in load_routes().items()}}


# --------------------------------------------------------------------------- tasks


@router.post("/clients/{client_id}/tasks", response_model=TaskOut, status_code=201)
def create_task(client_id: str, body: TaskIn, session: SessionDep, actor: ActorDep, background: BackgroundTasks,
                idempotency_key: Annotated[str | None, Header()] = None):
    get_or_404(session, Client, client_id)
    task, created = _task_or_409(runner.enqueue, session, agent=body.agent, client_id=client_id, input=body.input,
                                 actor=actor, idempotency_key=body.idempotency_key or idempotency_key)
    if created:
        session.commit()  # the background run uses its own session
        background.add_task(runner.run_task_by_id, task.id)
    return task


@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(session: SessionDep, client_id: str | None = None, status: str | None = None, agent: str | None = None,
               limit: int = Query(100, le=1000)):
    stmt = select(AgentTask)
    if client_id:
        stmt = stmt.where(AgentTask.client_id == client_id)
    if status:
        stmt = stmt.where(AgentTask.status == status)
    if agent:
        stmt = stmt.where(AgentTask.agent == agent)
    return session.execute(stmt.order_by(AgentTask.created_at.desc()).limit(limit)).scalars().all()


@router.get("/tasks/{task_id}", response_model=TaskDetail)
def get_task(task_id: str, session: SessionDep):
    return _detail(session, get_or_404(session, AgentTask, task_id))


@router.post("/tasks/{task_id}/decision", response_model=TaskOut)
def decide_task(task_id: str, body: DecisionIn, session: SessionDep, actor: ActorDep):
    task = get_or_404(session, AgentTask, task_id)
    return _task_or_409(runner.decide, session, task, decision=body.decision, actor=actor, note=body.note)


@router.post("/tasks/{task_id}/retry", response_model=TaskOut)
def retry_task(task_id: str, session: SessionDep, actor: ActorDep, background: BackgroundTasks):
    task = get_or_404(session, AgentTask, task_id)
    _task_or_409(runner.retry, session, task, actor=actor)
    session.commit()
    background.add_task(runner.run_task_by_id, task.id)
    return task


@router.post("/tasks/process-due")
def process_due(session: SessionDep, actor: ActorDep, limit: int = Query(20, le=100)):
    """Run queued tasks whose backoff has elapsed (what the worker loop does)."""
    done = runner.process_due(session, limit=limit)
    return {"processed": [{"id": t.id, "status": t.status} for t in done], "by": actor}


# --------------------------------------------------------------------------- intake document


@router.post("/intake/document", response_model=TaskDetail, status_code=201)
async def intake_document(session: SessionDep, actor: ActorDep, file: Annotated[UploadFile, File()],
                          client_id: Annotated[str | None, Form()] = None):
    """Run the intake agent on a document and create a draft profile from it (synchronously)."""
    if client_id:
        get_or_404(session, Client, client_id)
    data = await file.read(10 * 1024 * 1024 + 1)
    try:
        inp = document_input(file.filename or "document.txt", data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    task, _ = _task_or_409(runner.enqueue, session, agent="intake", client_id=client_id, input=inp, actor=actor)
    runner.run_task(session, task)
    return _detail(session, task)


# --------------------------------------------------------------------------- LLM mapping review


@router.post("/deployments/{deployment_id}/llm-review", response_model=TaskDetail, status_code=201)
def llm_review(deployment_id: str, session: SessionDep, actor: ActorDep):
    dep = get_or_404(session, ClientDeployment, deployment_id)
    if dep.status != "proposed":
        raise HTTPException(409, f"Deployment is {dep.status}; only proposed deployments are reviewed")
    task, _ = _task_or_409(runner.enqueue, session, agent="mapping_reviewer", client_id=dep.client_id,
                           input={"deployment_id": dep.id}, actor=actor)
    runner.run_task(session, task)
    return _detail(session, task)


@router.get("/deployments/{deployment_id}/suggestions", response_model=list[SuggestionOut])
def list_suggestions(deployment_id: str, session: SessionDep):
    get_or_404(session, ClientDeployment, deployment_id)
    return MR.suggestions_for(session, deployment_id)


@router.post("/mapping-suggestions/{suggestion_id}/decision", response_model=SuggestionOut)
def decide_suggestion(suggestion_id: str, body: SuggestionDecisionIn, session: SessionDep, actor: ActorDep):
    sug = get_or_404(session, MappingSuggestion, suggestion_id)
    try:
        return MR.decide(session, sug, decision=body.decision, actor=actor, note=body.note)
    except MR.SuggestionError as exc:
        session.commit()  # keep a 'stale' mark
        raise HTTPException(409, str(exc)) from exc


# --------------------------------------------------------------------------- usage & budgets


@router.get("/model-calls", response_model=list[ModelCallOut])
def list_model_calls(session: SessionDep, client_id: str | None = None, task_id: str | None = None,
                     limit: int = Query(200, le=2000)):
    stmt = select(ModelCall)
    if client_id:
        stmt = stmt.where(ModelCall.client_id == client_id)
    if task_id:
        stmt = stmt.where(ModelCall.task_id == task_id)
    return session.execute(stmt.order_by(ModelCall.ts.desc()).limit(limit)).scalars().all()


@router.get("/usage")
def usage(session: SessionDep):
    """Spend this month per client against budget, plus totals by model and task class."""
    since = month_start()
    rows = session.execute(
        select(ModelCall.client_id, ModelCall.model, ModelCall.task_class, func.count(), func.sum(ModelCall.input_tokens),
               func.sum(ModelCall.output_tokens), func.sum(ModelCall.cost_usd))
        .where(ModelCall.ts >= since).group_by(ModelCall.client_id, ModelCall.model, ModelCall.task_class)).all()
    clients = {c.id: c.name for c in session.execute(select(Client)).scalars()}
    per_client: dict[str, Any] = {}
    for cid, model, tclass, n, tin, tout, cost in rows:
        key = cid or "(none)"
        pc = per_client.setdefault(key, {"client_id": cid, "client": clients.get(cid, "(no client)"), "calls": 0,
                                         "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "breakdown": []})
        pc["calls"] += n
        pc["input_tokens"] += tin or 0
        pc["output_tokens"] += tout or 0
        pc["cost_usd"] = round(pc["cost_usd"] + (cost or 0), 6)
        pc["breakdown"].append({"model": model, "task_class": tclass, "calls": n, "cost_usd": round(cost or 0, 6)})
    for cid in clients:
        per_client.setdefault(cid, {"client_id": cid, "client": clients[cid], "calls": 0, "input_tokens": 0,
                                    "output_tokens": 0, "cost_usd": 0.0, "breakdown": []})
    for pc in per_client.values():
        if pc["client_id"]:
            pc["budget_usd"] = client_limit(session, pc["client_id"])
            pc["remaining_usd"] = round(pc["budget_usd"] - pc["cost_usd"], 6)
    return {"since": since.isoformat(), "provider": get_gateway().provider.name, "clients": list(per_client.values())}


@router.get("/clients/{client_id}/budget")
def get_budget(client_id: str, session: SessionDep):
    get_or_404(session, Client, client_id)
    return {"client_id": client_id, "monthly_limit_usd": client_limit(session, client_id),
            "spent_this_month_usd": client_spend(session, client_id),
            "custom": session.get(ClientBudget, client_id) is not None}


@router.put("/clients/{client_id}/budget")
def set_budget(client_id: str, body: BudgetIn, session: SessionDep, actor: ActorDep):
    get_or_404(session, Client, client_id)
    b = session.get(ClientBudget, client_id)
    before = snapshot(b) if b else None
    if b is None:
        b = ClientBudget(client_id=client_id, monthly_limit_usd=body.monthly_limit_usd, updated_by=actor)
        session.add(b)
    else:
        b.monthly_limit_usd, b.updated_by = body.monthly_limit_usd, actor
    session.flush()
    audit.record(session, actor=actor, action="budget.set", entity_type="client", entity_id=client_id,
                 before=before, after=snapshot(b))
    return get_budget(client_id, session)

