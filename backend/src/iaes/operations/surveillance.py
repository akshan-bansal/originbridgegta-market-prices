"""Scheduled market surveillance (C14).

A run, per client, on the cadence in the deployment: check price monitors (C12), raise conditional alerts (C17),
draft supplier follow-ups (C15) and document requests (C16), then record an outcomes snapshot. Each step runs
only if its capability is enabled. Nothing is sent: drafts wait in the approval inbox.

Optionally (IAES_SURVEILLANCE_AGENT_TASKS=1) a run also queues a market-agent task, which goes through the
model gateway and the client's budget like any other task.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit
from iaes.data.models import ClientDeployment, SupplierDossier, SurveillanceRun
from iaes.operations import alerts, documents, followups, outcomes
from iaes.procurement import common as C
from iaes.procurement import monitoring

SYSTEM = "system:surveillance"
CADENCE = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}


def _enabled(dep: ClientDeployment) -> set[str]:
    return {c["id"] for c in dep.capabilities}


def run(session: Session, client_id: str, *, trigger: str, actor: str = SYSTEM,
        now: datetime | None = None) -> SurveillanceRun:
    dep = C.require_capability(session, client_id, "C14")
    caps = _enabled(dep)
    r = SurveillanceRun(client_id=client_id, deployment_id=dep.id, trigger=trigger, triggered_by=actor,
                        started_at=now or C.now())
    session.add(r)
    session.flush()
    steps: list[dict[str, Any]] = []
    summary: dict[str, Any] = {"events": 0, "alerts": 0, "drafts": 0, "agent_tasks": 0}

    def step(name: str, cap: str, fn) -> None:  # noqa: ANN001
        if cap not in caps:
            steps.append({"step": name, "capability": cap, "status": "skipped", "detail": "not in deployment"})
            return
        try:
            with session.begin_nested():
                detail = fn()
            steps.append({"step": name, "capability": cap, "status": "ok", **detail})
        except Exception as exc:  # noqa: BLE001 - one failing step must not stop the others
            steps.append({"step": name, "capability": cap, "status": "error", "detail": str(exc)[:500]})

    def monitors() -> dict[str, Any]:
        monitoring.provision_rules(session, dep, SYSTEM)
        evs = monitoring.evaluate(session, client_id)
        summary["events"] += len(evs)
        return {"new": len(evs), "items": [e.message for e in evs]}

    def agent_task() -> dict[str, Any]:
        if os.environ.get("IAES_SURVEILLANCE_AGENT_TASKS", "0") != "1":
            return {"detail": "off (set IAES_SURVEILLANCE_AGENT_TASKS=1 to queue a market-agent task per run)"}
        from iaes.orchestrator import runner
        day = (now or C.now()).date().isoformat()
        task, created = runner.enqueue(session, agent="market", client_id=client_id, input={}, actor=SYSTEM,
                                       idempotency_key=f"surveillance:{client_id}:{day}")
        summary["agent_tasks"] += int(created)
        return {"task_id": task.id, "new": int(created)}

    def raise_alerts() -> dict[str, Any]:
        new = alerts.evaluate(session, client_id, run_id=r.id)
        summary["alerts"] += len(new)
        return {"new": len(new), "items": [a.title for a in new]}

    def drafts() -> dict[str, Any]:
        new = followups.draft_all(session, client_id, SYSTEM, run_id=r.id)
        summary["drafts"] += len(new)
        return {"new": len(new), "items": [a.subject for a in new]}

    def doc_requests() -> dict[str, Any]:
        made = []
        sids = {d.supplier_id for d in session.execute(select(SupplierDossier).where(
            SupplierDossier.client_id == client_id, SupplierDossier.recommendation == "needs_documents")).scalars()}
        for sid in sorted(sids):
            act = documents.draft_request(session, client_id, sid, SYSTEM, run_id=r.id)
            if act is not None and act.surveillance_run_id == r.id:
                made.append(act.subject)
        summary["drafts"] += len(made)
        return {"new": len(made), "items": made}

    step("Check price monitors", "C12", monitors)
    step("Queue market agent", "C4", agent_task)
    step("Raise conditional alerts", "C17", raise_alerts)
    step("Draft supplier follow-ups", "C15", drafts)
    step("Draft document requests", "C16", doc_requests)
    snap = outcomes.record(session, dep, SYSTEM)
    steps.append({"step": "Record outcomes", "capability": "C14", "status": "ok", "snapshot_id": snap.id})

    r.steps, r.summary = steps, summary
    r.status = "failed" if any(s["status"] == "error" for s in steps) else "completed"
    r.finished_at = C.now()
    session.flush()
    audit.record(session, actor=actor, actor_type="system" if actor.startswith("system:") else "user",
                 action=f"surveillance.{r.status}", entity_type="surveillance_run", entity_id=r.id,
                 after={"trigger": trigger, "summary": summary, "steps": [(s["step"], s["status"]) for s in steps]})
    return r


def cadence(dep: ClientDeployment) -> timedelta:
    cfg = next((c.get("config", {}) for c in dep.capabilities if c["id"] == "C14"), {})
    return CADENCE.get(cfg.get("cadence", "daily"), CADENCE["daily"])


def due(session: Session, now: datetime | None = None) -> list[tuple[str, datetime | None]]:
    """Clients whose surveillance is due: approved deployment with C14, and no run within its cadence."""
    now = now or C.now()
    out = []
    deps = session.execute(select(ClientDeployment).where(ClientDeployment.status == "approved")
                           .order_by(ClientDeployment.version)).scalars()
    latest: dict[str, ClientDeployment] = {}
    for d in deps:
        latest[d.client_id] = d
    for client_id, dep in latest.items():
        if "C14" not in _enabled(dep):
            continue
        last = session.execute(select(SurveillanceRun.started_at).where(
            SurveillanceRun.client_id == client_id, SurveillanceRun.trigger == "schedule")
            .order_by(SurveillanceRun.started_at.desc())).scalars().first()
        if last is None or last + cadence(dep) <= now:
            out.append((client_id, last))
    return out


def run_due(session: Session, now: datetime | None = None) -> list[SurveillanceRun]:
    return [run(session, cid, trigger="schedule", now=now) for cid, _ in due(session, now)]
