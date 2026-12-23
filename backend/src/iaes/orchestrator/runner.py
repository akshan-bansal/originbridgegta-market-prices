"""Agent task runner: state machine, retries with backoff, idempotency, the agent loop,
independent review and confidence scoring.

    queued -> running -> needs_review -> approved | rejected
                 |  \\-> queued (transient error, backoff)
                 \\----> failed (retries exhausted or permanent error) -> queued (manual retry)

Nothing an agent produces is acted on automatically: every finished task waits in
needs_review for a named person.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import AgentTask, ClientDeployment, ModelCall, utcnow
from iaes.data.serialise import snapshot
from iaes.orchestrator.gateway import (
    BudgetExceeded,
    Gateway,
    GatewayError,
    ModelRequest,
    ModelResponse,
    TransientModelError,
    get_gateway,
)
from iaes.orchestrator.registry import AgentSpec, get_spec
from iaes.orchestrator.tools import TOOLS, ToolContext, ToolError

TRANSITIONS: dict[str, set[str]] = {
    "queued": {"running"},
    "running": {"needs_review", "queued", "failed"},
    "needs_review": {"approved", "rejected"},
    "failed": {"queued"},
    "approved": set(),
    "rejected": set(),
}
LOW_CONFIDENCE = 0.6
SYSTEM_ACTOR = "system:orchestrator"


class TaskError(ValueError):
    """Bad request against the task lifecycle (maps to HTTP 409)."""


class AgentError(RuntimeError):
    """The agent could not produce valid output (permanent)."""


def backoff_seconds(attempt: int) -> float:
    base = float(os.environ.get("IAES_TASK_BACKOFF_BASE", "5"))
    return min(base * (2 ** max(attempt - 1, 0)), 600.0)


def transition(session: Session, task: AgentTask, to: str, *, actor: str = SYSTEM_ACTOR,
               actor_type: str = "system", note: str | None = None, before: dict | None = None) -> None:
    if to not in TRANSITIONS[task.status]:
        raise TaskError(f"Task is {task.status}; cannot move to {to}")
    before = before or snapshot(task)
    frm = task.status
    task.status = to
    session.flush()
    audit.record(session, actor=actor, actor_type=actor_type, action=f"agent_task.{to}", entity_type="agent_task",
                 entity_id=task.id, before=before, after=snapshot(task), note=note or f"{frm} -> {to}")


# --------------------------------------------------------------------------- enqueue / decide


def capability_enabled(session: Session, client_id: str, capability_id: str) -> bool:
    dep = session.execute(select(ClientDeployment).where(ClientDeployment.client_id == client_id,
                                                         ClientDeployment.status == "approved")
                          .order_by(ClientDeployment.version.desc())).scalars().first()
    return bool(dep and any(c["id"] == capability_id for c in dep.capabilities))


def enqueue(session: Session, *, agent: str, client_id: str | None, input: dict[str, Any], actor: str,
            idempotency_key: str | None = None, max_attempts: int = 3) -> tuple[AgentTask, bool]:
    """Create a queued task. Returns (task, created). Re-sending the same idempotency key returns the original task."""
    try:
        spec = get_spec(agent)
    except KeyError as exc:
        raise TaskError(str(exc)) from exc
    if idempotency_key:
        existing = session.execute(select(AgentTask).where(AgentTask.idempotency_key == idempotency_key)).scalar_one_or_none()
        if existing:
            if existing.agent != agent or existing.client_id != client_id or existing.input != input:
                raise TaskError("Idempotency key was already used for a different request")
            return existing, False
    if spec.capability_id and spec.capability_id != "C8":
        if not client_id:
            raise TaskError(f"Agent '{agent}' runs for a client")
        if not capability_enabled(session, client_id, spec.capability_id):
            raise TaskError(f"{spec.title} ({spec.capability_id}) is not enabled in this client's approved deployment")
    task = AgentTask(agent=agent, client_id=client_id, capability_id=spec.capability_id, input=input,
                     idempotency_key=idempotency_key or f"auto:{uuid.uuid4()}", max_attempts=max_attempts,
                     status="queued", next_attempt_at=utcnow(), created_by=actor)
    session.add(task)
    session.flush()
    audit.record(session, actor=actor, action="agent_task.queued", entity_type="agent_task", entity_id=task.id,
                 after=snapshot(task))
    return task, True


def decide(session: Session, task: AgentTask, *, decision: str, actor: str, note: str | None = None) -> AgentTask:
    if decision not in ("approve", "reject"):
        raise TaskError("decision must be 'approve' or 'reject'")
    if decision == "reject" and not note:
        raise TaskError("Rejecting an agent output requires a note")
    if task.status != "needs_review":
        raise TaskError(f"Task is {task.status}; only outputs waiting for review can be decided")
    before = snapshot(task)
    task.decided_by, task.decided_at, task.decision_note = actor, utcnow(), note
    transition(session, task, "approved" if decision == "approve" else "rejected", actor=actor, actor_type="user",
               note=note, before=before)
    return task


def retry(session: Session, task: AgentTask, *, actor: str) -> AgentTask:
    if task.status != "failed":
        raise TaskError(f"Task is {task.status}; only failed tasks can be retried")
    before = snapshot(task)
    task.attempts, task.next_attempt_at, task.last_error = 0, utcnow(), None
    transition(session, task, "queued", actor=actor, actor_type="user", note="manual retry", before=before)
    return task


# --------------------------------------------------------------------------- agent loop


class Execution:
    """Everything one agent run produced, for review, scoring and provenance."""

    def __init__(self, ctx: ToolContext, prompt: Any) -> None:
        self.ctx = ctx
        self.prompt = prompt
        self.output: dict[str, Any] = {}
        self.first: ModelResponse | None = None
        self.last: ModelResponse | None = None
        self.calls: list[str] = []


def _prompt_text(prompt: Any) -> str:
    if isinstance(prompt, str):
        return prompt
    return "\n".join(b.get("text", f"[{b.get('type')}]") for b in prompt if isinstance(b, dict))


def execute(session: Session, gw: Gateway, spec: AgentSpec, *, client_id: str | None, task_id: str | None,
            input: dict[str, Any], validator=None) -> Execution:  # noqa: ANN001
    ctx = ToolContext(session=session, client_id=client_id)
    prompt = spec.build_prompt(input, ctx)
    ex = Execution(ctx, prompt)
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    tools = [TOOLS[n].schema() for n in spec.tools]
    for _ in range(spec.max_turns):
        resp = gw.call(session, ModelRequest(task_class=spec.task_class, system=spec.system_prompt, messages=messages,
                                             tools=tools, output_schema=spec.output_schema, client_id=client_id,
                                             task_id=task_id, mock_key=spec.name))
        ex.first = ex.first or resp
        ex.last = resp
        ex.calls.append(resp.call_id)
        if resp.stop_reason == "tool_use":
            # Pass the assistant content back unchanged (keeps thinking blocks valid), then all results in one turn.
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for tu in resp.tool_uses():
                tool = TOOLS.get(tu["name"]) if tu["name"] in spec.tools else None
                try:
                    if tool is None:
                        raise ToolError(f"Tool {tu['name']} is not available to this agent")
                    out, err = tool.run(ctx, dict(tu["input"] or {})), False
                except (ToolError, TypeError) as exc:
                    out, err = {"error": str(exc)}, True
                results.append({"type": "tool_result", "tool_use_id": tu["id"], "content": json.dumps(out, default=str),
                                "is_error": err})
            messages.append({"role": "user", "content": results})
            continue
        if resp.stop_reason == "max_tokens":
            raise AgentError("Output was cut off at the token limit")
        data = resp.json()
        if validator is not None:
            try:
                data = validator.model_validate(data).model_dump()
            except ValidationError as exc:
                raise AgentError(f"Output does not match the schema: {exc}") from exc
        ex.output = data
        return ex
    raise AgentError(f"No final answer after {spec.max_turns} turns")


# --------------------------------------------------------------------------- review & confidence


def cited_ids(output: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for key in ("findings", "recommendations"):
        for item in output.get(key, []):
            for e in item.get("evidence", []):
                if e not in ids:
                    ids.append(e)
    return ids


def citation_validity(output: dict[str, Any], ctx: ToolContext) -> float:
    items = output.get("findings", []) + output.get("recommendations", [])
    if not items:
        return 0.0
    ok = sum(1 for i in items if i.get("evidence") and all(e in ctx.cited for e in i["evidence"]))
    return round(ok / len(items), 3)


def data_quality(output: dict[str, Any], ctx: ToolContext) -> float:
    cites = [ctx.cited[e] for e in cited_ids(output) if e in ctx.cited]
    if not cites:
        return 0.0
    q = sum(c.quality for c in cites) / len(cites)
    dates = [datetime.fromisoformat(c.observed_at) for c in cites if c.observed_at]
    if dates:
        age = (ctx.now - max(dates)).days
        q *= 1.0 if age <= 14 else 0.7 if age <= 45 else 0.4
    return round(q, 3)


def score(review: dict[str, Any] | None, output: dict[str, Any], ctx: ToolContext) -> tuple[float, dict[str, Any]]:
    cv, dq = citation_validity(output, ctx), data_quality(output, ctx)
    rs = review["score"] if review else 0.5
    conf = 0.45 * rs + 0.30 * cv + 0.25 * dq
    if review and review["verdict"] == "fail":
        conf = min(conf, 0.3)
    conf = round(conf, 3)
    return conf, {"reviewer_score": rs, "reviewer_verdict": review["verdict"] if review else None,
                  "citation_validity": cv, "data_quality": dq,
                  "weights": {"reviewer": 0.45, "citations": 0.30, "data": 0.25},
                  "low_confidence": conf < LOW_CONFIDENCE}


def independent_review(session: Session, gw: Gateway, spec: AgentSpec, ex: Execution, *, client_id: str | None,
                       task_id: str | None) -> dict[str, Any]:
    from iaes.orchestrator.agents import ReviewOutput, review_prompt

    reviewer = get_spec("reviewer")
    prompt = review_prompt(spec.name, _prompt_text(ex.prompt), ex.ctx.facts, ex.output)
    rex = execute(session, gw, reviewer, client_id=client_id, task_id=task_id, input={"prompt": prompt},
                  validator=ReviewOutput)
    ex.calls.extend(rex.calls)
    return {**rex.output, "model": rex.last.model if rex.last else None,
            "prompt_hash": rex.first.prompt_hash if rex.first else None}


# --------------------------------------------------------------------------- run


def run_task(session: Session, task: AgentTask, gw: Gateway | None = None) -> AgentTask:
    """Run one queued task to needs_review (or back to queued / failed). Commits nothing; the caller does."""
    gw = gw or get_gateway()
    spec = get_spec(task.agent)
    validator, on_success = spec.validator, spec.on_success
    before = snapshot(task)
    task.attempts += 1
    task.started_at = utcnow()
    transition(session, task, "running", before=before, note=f"attempt {task.attempts} of {task.max_attempts}")
    try:
        ex = execute(session, gw, spec, client_id=task.client_id, task_id=task.id, input=task.input, validator=validator)
        if on_success is not None:
            ex.output = on_success(session, task, ex) or ex.output
        review = independent_review(session, gw, spec, ex, client_id=task.client_id, task_id=task.id) \
            if spec.reviewed else None
        if spec.reviewed:
            conf, breakdown = score(review, ex.output, ex.ctx)
        else:
            conf, breakdown = (ex.output.get("confidence") if isinstance(ex.output, dict) else None), None
    except TransientModelError as exc:
        before = snapshot(task)
        task.last_error = str(exc)[:2000]
        if task.attempts < task.max_attempts:
            task.next_attempt_at = utcnow() + timedelta(seconds=backoff_seconds(task.attempts))
            transition(session, task, "queued", before=before,
                       note=f"transient error, retry at {task.next_attempt_at.isoformat()}: {task.last_error}")
        else:
            task.finished_at = utcnow()
            transition(session, task, "failed", before=before, note=f"retries exhausted: {task.last_error}")
        return task
    except (GatewayError, AgentError, ToolError, ValueError) as exc:
        before = snapshot(task)
        kind = "budget exceeded" if isinstance(exc, BudgetExceeded) else type(exc).__name__
        task.last_error = f"{kind}: {exc}"[:2000]
        task.finished_at = utcnow()
        transition(session, task, "failed", before=before, note=task.last_error)
        return task

    before = snapshot(task)
    task.output = ex.output
    task.citations = [vars(ex.ctx.cited[c]) for c in cited_ids(ex.output) if c in ex.ctx.cited] \
        or [vars(c) for c in ex.ctx.cited.values()]
    task.review = review
    task.confidence, task.confidence_breakdown = conf, breakdown
    task.model = ex.last.model if ex.last else None
    task.prompt_hash = ex.first.prompt_hash if ex.first else None
    task.finished_at = utcnow()
    task.last_error = None
    provenance.record(
        session, entity_type="agent_task", entity_id=task.id,
        derived_from=[provenance.ref(c["entity_type"], c["entity_id"], c["label"]) for c in task.citations],
        transform=f"agent.{spec.name}", transform_version=spec.version, model=task.model, prompt_hash=task.prompt_hash,
        details={"model_calls": ex.calls, "confidence": conf, "review_verdict": review["verdict"] if review else None,
                 "reviewer_model": review.get("model") if review else None,
                 "reviewer_prompt_hash": review.get("prompt_hash") if review else None},
    )
    note = "low confidence: review carefully" if breakdown and breakdown["low_confidence"] else None
    transition(session, task, "needs_review", before=before, note=note)
    return task


def due_tasks(session: Session, now: datetime | None = None, limit: int = 20) -> list[AgentTask]:
    now = now or datetime.now(UTC)
    stmt = select(AgentTask).where(AgentTask.status == "queued").order_by(AgentTask.created_at).limit(limit)
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    return [t for t in session.execute(stmt).scalars() if t.next_attempt_at is None or t.next_attempt_at <= now]


def process_due(session: Session, gw: Gateway | None = None, now: datetime | None = None, limit: int = 20) -> list[AgentTask]:
    return [run_task(session, t, gw) for t in due_tasks(session, now, limit)]


def run_task_by_id(task_id: str) -> None:
    """Background entry point: own session, own commit."""
    from iaes.data.db import session_scope

    with session_scope() as s:
        task = s.get(AgentTask, task_id)
        if task is not None and task.status == "queued":
            run_task(s, task)


def task_calls(session: Session, task_id: str) -> list[ModelCall]:
    return list(session.execute(select(ModelCall).where(ModelCall.task_id == task_id).order_by(ModelCall.ts)).scalars())


def input_key(agent: str, client_id: str | None, input: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps([agent, client_id, input], sort_keys=True).encode()).hexdigest()
