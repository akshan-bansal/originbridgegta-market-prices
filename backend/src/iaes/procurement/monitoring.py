"""Commodity and provincial price monitoring (C12).

Rules come from the approved deployment (threshold % move per commodity and region, and the client's
target price as a ceiling). Evaluation raises one event per rule and observation; people acknowledge or
dismiss events, which later feeds alert precision (M5 outcomes).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import ClientDeployment, MonitorEvent, MonitorRule, Observation
from iaes.data.serialise import snapshot
from iaes.procurement import common as C

SYSTEM = "system:monitor"


def provision_rules(session: Session, dep: ClientDeployment, actor: str) -> list[dict[str, Any]]:
    """Create the monitoring rules an approved deployment with C12 calls for. Idempotent."""
    if not any(c["id"] == "C12" for c in dep.capabilities):
        return []
    _, data = C.client_profile(session, dep)
    cfg = C.cap_config(dep, "C12")
    threshold = float(cfg.get("threshold_pct") or data.preferences.alert_threshold_pct or 5)
    regions = cfg.get("regions") or data.geography.provinces
    out = []
    for line in data.demand_lines:
        if line.commodity_code not in (cfg.get("commodities") or [line.commodity_code]):
            continue
        for region in regions:
            specs = [("pct_move", threshold, None)]
            if line.target_price and line.target_price.max:
                specs.append(("above", float(line.target_price.max), line.target_price.currency))
            for kind, value, cur in specs:
                existing = session.execute(select(MonitorRule).where(
                    MonitorRule.client_id == dep.client_id, MonitorRule.commodity_code == line.commodity_code,
                    MonitorRule.region == region, MonitorRule.kind == kind)).scalar_one_or_none()
                code = f"{line.commodity_code} {region} {kind} {value:g}"
                if existing:
                    out.append({"type": "monitor_rule", "id": existing.id, "action": "exists", "code": code})
                    continue
                rule = MonitorRule(client_id=dep.client_id, commodity_code=line.commodity_code, region=region,
                                   kind=kind, threshold=value, currency=cur, window_days=28,
                                   origin=f"deployment:{dep.id}", created_by=actor)
                session.add(rule)
                session.flush()
                provenance.record(session, entity_type="monitor_rule", entity_id=rule.id,
                                  derived_from=[provenance.ref("client_deployment", dep.id, "C12 config"),
                                                provenance.ref("demand_profile", dep.profile_id,
                                                               "target price" if kind == "above" else "alert threshold")],
                                  transform="provision.monitor_rule", transform_version="1.0")
                audit.record(session, actor="system:provisioner", actor_type="system", action="monitor_rule.created",
                             entity_type="monitor_rule", entity_id=rule.id, after=snapshot(rule),
                             note=f"from deployment v{dep.version}, approved by {actor}")
                out.append({"type": "monitor_rule", "id": rule.id, "action": "created", "code": code})
    return out


def describe(rule: MonitorRule) -> str:
    if rule.kind == "pct_move":
        return f"{rule.commodity_code} {rule.region}: move of {rule.threshold:g}% or more over {rule.window_days} days"
    word = "above" if rule.kind == "above" else "below"
    return f"{rule.commodity_code} {rule.region}: price {word} {rule.threshold:g} {rule.currency or ''}".strip()


def _series(session: Session, rule: MonitorRule) -> list[Observation]:
    return list(session.execute(select(Observation).where(
        Observation.commodity_code == rule.commodity_code, Observation.region == rule.region,
        Observation.status == "accepted", Observation.metric == "price")
        .order_by(Observation.observed_at)).scalars())


def check(session: Session, rule: MonitorRule) -> dict[str, Any] | None:
    """Does the rule fire on the latest observation? Returns the event fields, or None."""
    points = _series(session, rule)
    if not points:
        return None
    latest = points[-1]
    if rule.kind == "pct_move":
        cutoff = latest.observed_at - timedelta(days=rule.window_days)
        before = [p for p in points if p.observed_at <= cutoff]
        if not before:
            return None
        base = before[-1]
        change = (latest.value - base.value) / base.value * 100
        if abs(change) < rule.threshold:
            return None
        return {"observation": latest, "baseline": base, "change_pct": round(change, 2),
                "message": f"{rule.commodity_code} in {rule.region} {'rose' if change > 0 else 'fell'} "
                           f"{abs(change):.1f}% in {(latest.observed_at - base.observed_at).days} days "
                           f"({base.value:.2f} -> {latest.value:.2f} {latest.currency}/{latest.unit}), "
                           f"threshold {rule.threshold:g}%"}
    if rule.currency and latest.currency != rule.currency:
        return None
    fired = latest.value > rule.threshold if rule.kind == "above" else latest.value < rule.threshold
    if not fired:
        return None
    diff = (latest.value - rule.threshold) / rule.threshold * 100
    return {"observation": latest, "baseline": None, "change_pct": round(diff, 2),
            "message": f"{rule.commodity_code} in {rule.region} is {latest.value:.2f} {latest.currency}/{latest.unit} "
                       f"on {latest.observed_at.date().isoformat()}, {abs(diff):.1f}% "
                       f"{'above' if rule.kind == 'above' else 'below'} the target of {rule.threshold:g}"}


def evaluate(session: Session, client_id: str) -> list[MonitorEvent]:
    """Run every active rule for the client. Returns only newly raised events (re-runs are idempotent)."""
    C.require_capability(session, client_id, "C12")
    rules = session.execute(select(MonitorRule).where(MonitorRule.client_id == client_id,
                                                      MonitorRule.active.is_(True))).scalars()
    new: list[MonitorEvent] = []
    for rule in rules:
        hit = check(session, rule)
        if not hit:
            continue
        obs = hit["observation"]
        dup = session.execute(select(MonitorEvent).where(MonitorEvent.rule_id == rule.id,
                                                         MonitorEvent.observation_id == obs.id)).scalar_one_or_none()
        if dup:
            continue
        base = hit["baseline"]
        ev = MonitorEvent(rule_id=rule.id, client_id=client_id, observation_id=obs.id,
                          baseline_observation_id=base.id if base else None, value=obs.value,
                          baseline_value=base.value if base else None, change_pct=hit["change_pct"],
                          message=hit["message"])
        session.add(ev)
        session.flush()
        refs = [provenance.ref("monitor_rule", rule.id, describe(rule)),
                provenance.ref("observation", obs.id, C.obs_label(obs))]
        if base:
            refs.append(provenance.ref("observation", base.id, f"baseline {C.obs_label(base)}"))
        provenance.record(session, entity_type="monitor_event", entity_id=ev.id, derived_from=refs,
                          transform=f"monitor.{rule.kind}", transform_version="1.0")
        audit.record(session, actor=SYSTEM, actor_type="system", action="monitor.event_raised",
                     entity_type="monitor_event", entity_id=ev.id, after=snapshot(ev))
        new.append(ev)
    return new


def decide(session: Session, ev: MonitorEvent, *, decision: str, actor: str, note: str | None) -> MonitorEvent:
    if decision not in ("acknowledge", "dismiss"):
        raise C.ProcurementError("Decision must be acknowledge or dismiss")
    if ev.status != "open":
        raise C.ProcurementError(f"Event is already {ev.status}")
    if decision == "dismiss" and not (note and note.strip()):
        raise C.ProcurementError("Dismissing needs a note (it is used to tune the rules)")
    before = snapshot(ev)
    ev.status = "acknowledged" if decision == "acknowledge" else "dismissed"
    ev.decided_by, ev.decided_at, ev.decision_note = actor, C.now(), note
    session.flush()
    audit.record(session, actor=actor, action=f"monitor.event_{ev.status}", entity_type="monitor_event",
                 entity_id=ev.id, before=before, after=snapshot(ev), note=note)
    return ev


def set_rule(session: Session, rule: MonitorRule, *, actor: str, threshold: float | None = None,
             active: bool | None = None) -> MonitorRule:
    before = snapshot(rule)
    if threshold is not None:
        if threshold <= 0:
            raise C.ProcurementError("Threshold must be positive")
        rule.threshold = threshold
    if active is not None:
        rule.active = active
    session.flush()
    audit.record(session, actor=actor, action="monitor_rule.updated", entity_type="monitor_rule", entity_id=rule.id,
                 before=before, after=snapshot(rule))
    return rule
