"""Outcome tracking (lifecycle stage 6): what each capability of a deployment actually produced, and how people
responded to it. Reported per capability and per rule, so the rule table and mapper can be tuned from evidence.

Every capability reports `feedback` as a (positive, negative) pair of human decisions where one exists, so the
per-rule view can compare rules on the same footing.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iaes.data import audit
from iaes.data.models import (
    AgentTask,
    Alert,
    ClientDeployment,
    Commodity,
    LandedCostScenario,
    MappingSuggestion,
    MonitorEvent,
    Observation,
    OutboundAction,
    OutcomeBaseline,
    OutcomeSnapshot,
    Rfq,
    RfqQuote,
    SupplierDocument,
    SupplierDossier,
    SurveillanceRun,
)
from iaes.data.serialise import snapshot
from iaes.procurement import common as C

AGENT_OF = {"C4": "market", "C5": "supplier", "C6": "quant", "C7": "compliance", "C19": "demand", "C20": "trade"}


def _rate(pos: int, neg: int) -> float | None:
    return round(pos / (pos + neg), 3) if pos + neg else None


def set_baseline(session: Session, client_id: str, commodity: str, landed_cost: float, currency: str, source: str,
                 actor: str) -> OutcomeBaseline:
    if landed_cost <= 0:
        raise C.ProcurementError("Baseline landed cost must be positive")
    b = session.execute(select(OutcomeBaseline).where(OutcomeBaseline.client_id == client_id,
                                                      OutcomeBaseline.commodity_code == commodity)).scalar_one_or_none()
    before = snapshot(b) if b else None
    if b is None:
        b = OutcomeBaseline(client_id=client_id, commodity_code=commodity, landed_cost=landed_cost,
                            currency=currency.upper(), source=source, set_by=actor)
        session.add(b)
    else:
        b.landed_cost, b.currency, b.source, b.set_by = landed_cost, currency.upper(), source, actor
    session.flush()
    audit.record(session, actor=actor, action="outcome.baseline_set", entity_type="outcome_baseline", entity_id=b.id,
                 before=before, after=snapshot(b))
    return b


def _count(session: Session, stmt) -> int:  # noqa: ANN001
    return session.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0


def _savings(session: Session, client_id: str, dep: ClientDeployment) -> list[dict[str, Any]]:
    _, data = C.client_profile(session, dep)
    out = []
    for line in data.demand_lines:
        sc = session.execute(select(LandedCostScenario).where(LandedCostScenario.client_id == client_id,
                                                              LandedCostScenario.commodity_code == line.commodity_code)
                             .order_by(LandedCostScenario.created_at.desc())).scalars().first()
        base = session.execute(select(OutcomeBaseline).where(OutcomeBaseline.client_id == client_id,
                                                             OutcomeBaseline.commodity_code == line.commodity_code)
                               ).scalar_one_or_none()
        if base:
            baseline, cur, basis = base.landed_cost, base.currency, f"recorded baseline ({base.source})"
        elif line.target_price and line.target_price.max:
            baseline, cur, basis = line.target_price.max, line.target_price.currency, \
                "no baseline recorded: using the client's target price"
        else:
            baseline, cur, basis = None, None, "no baseline"
        best = sc.summary.get("best_total") if sc else None
        per_t = round(baseline - best, 2) if baseline is not None and best is not None and sc.currency == cur else None
        out.append({"commodity": line.commodity_code, "baseline": baseline, "currency": cur, "basis": basis,
                    "best_landed": best, "scenario_id": sc.id if sc else None, "saving_per_t": per_t,
                    "annual_volume": line.annual_volume,
                    "annual_saving": round(per_t * line.annual_volume, 0) if per_t is not None and line.annual_volume else None})
    return out


def capability_metrics(session: Session, client_id: str, dep: ClientDeployment, cap_id: str) -> dict[str, Any]:
    """Metrics and human feedback for one capability. Feedback = (positive, negative) human decisions."""
    m: dict[str, Any] = {}
    pos = neg = 0
    measured = True
    if cap_id == "C1":
        _, data = C.client_profile(session, dep)
        codes = [ln.commodity_code for ln in data.demand_lines]
        m["commodities_registered"] = _count(session, select(Commodity.id).where(Commodity.code.in_(codes)))
    elif cap_id == "C2":
        _, data = C.client_profile(session, dep)
        codes = [ln.commodity_code for ln in data.demand_lines]
        st = Counter(dict(session.execute(select(Observation.status, func.count()).where(
            Observation.commodity_code.in_(codes)).group_by(Observation.status)).all()))
        m.update({"observations_accepted": st.get("accepted", 0), "quarantined": st.get("quarantined", 0),
                  "rejected": st.get("rejected", 0)})
        measured = True
    elif cap_id == "C3":
        m["note"] = "Provenance and audit are verified by GET /audit/verify; no per-client outcome."
        measured = False
    elif cap_id in AGENT_OF:
        st = Counter(dict(session.execute(select(AgentTask.status, func.count()).where(
            AgentTask.client_id == client_id, AgentTask.agent == AGENT_OF[cap_id]).group_by(AgentTask.status)).all()))
        conf = session.execute(select(func.avg(AgentTask.confidence)).where(
            AgentTask.client_id == client_id, AgentTask.agent == AGENT_OF[cap_id],
            AgentTask.confidence.is_not(None))).scalar()
        pos, neg = st.get("approved", 0), st.get("rejected", 0)
        m.update({"tasks": sum(st.values()), "approved": pos, "rejected": neg, "failed": st.get("failed", 0),
                  "awaiting_review": st.get("needs_review", 0), "mean_confidence": round(conf, 3) if conf else None})
    elif cap_id == "C8":
        tasks = list(session.execute(select(AgentTask).where(AgentTask.client_id == client_id,
                                                             AgentTask.status.in_(["approved", "rejected"]))).scalars())
        flagged = [t for t in tasks if (t.confidence_breakdown or {}).get("low_confidence")]
        unflagged = [t for t in tasks if t.confidence_breakdown and not t.confidence_breakdown.get("low_confidence")]
        # The reviewer is right when flagged outputs get rejected and unflagged ones get approved.
        pos = sum(t.status == "rejected" for t in flagged) + sum(t.status == "approved" for t in unflagged)
        neg = sum(t.status == "approved" for t in flagged) + sum(t.status == "rejected" for t in unflagged)
        sug = Counter(dict(session.execute(select(MappingSuggestion.status, func.count())
                                           .join(ClientDeployment, ClientDeployment.id == MappingSuggestion.deployment_id)
                                           .where(ClientDeployment.client_id == client_id)
                                           .group_by(MappingSuggestion.status)).all()))
        m.update({"decided_outputs": len(tasks), "flagged_low_confidence": len(flagged),
                  "reviewer_agreement": _rate(pos, neg),
                  "mapping_suggestions_accepted": sug.get("accepted", 0),
                  "mapping_suggestions_rejected": sug.get("rejected", 0)})
    elif cap_id == "C9":
        recs = Counter(r for (r,) in session.execute(select(SupplierDossier.recommendation).where(
            SupplierDossier.client_id == client_id)).all())
        m.update({"dossiers": sum(recs.values()), **{f"recommended_{k}": v for k, v in recs.items()}})
    elif cap_id == "C10":
        rfqs = list(session.execute(select(Rfq).where(Rfq.client_id == client_id)).scalars())
        invited = {(r.id, s) for r in rfqs for s in r.invited_supplier_ids}
        quoted = {(q.rfq_id, q.supplier_id) for q in session.execute(
            select(RfqQuote).where(RfqQuote.rfq_id.in_([r.id for r in rfqs]))).scalars()} if rfqs else set()
        pos, neg = len(invited & quoted), len(invited - quoted)
        m.update({"rfqs": len(rfqs), "dispatch_approved": sum(r.status == "dispatch_approved" for r in rfqs),
                  "suppliers_invited": len(invited), "quotes_received": len(quoted),
                  "supplier_response_rate": _rate(pos, neg)})
    elif cap_id == "C11":
        sav = _savings(session, client_id, dep)
        m.update({"scenarios": _count(session, select(LandedCostScenario.id).where(
            LandedCostScenario.client_id == client_id)), "savings": sav,
            "annual_savings_found": sum(s["annual_saving"] or 0 for s in sav if (s["annual_saving"] or 0) > 0)})
    elif cap_id == "C12":
        st = Counter(dict(session.execute(select(MonitorEvent.status, func.count()).where(
            MonitorEvent.client_id == client_id).group_by(MonitorEvent.status)).all()))
        pos, neg = st.get("acknowledged", 0), st.get("dismissed", 0)
        m.update({"events": sum(st.values()), "acknowledged": pos, "dismissed": neg, "open": st.get("open", 0),
                  "alert_precision": _rate(pos, neg)})
    elif cap_id == "C13":
        m["note"] = "Matches are computed on request and not stored; measured through C10 invitations and quotes."
        measured = False
    elif cap_id == "C14":
        runs = list(session.execute(select(SurveillanceRun).where(SurveillanceRun.client_id == client_id)
                                    .order_by(SurveillanceRun.started_at)).scalars())
        m.update({"runs": len(runs), "completed": sum(r.status == "completed" for r in runs),
                  "failed": sum(r.status == "failed" for r in runs),
                  "scheduled": sum(r.trigger == "schedule" for r in runs),
                  "last_run": runs[-1].started_at.isoformat() if runs else None})
    elif cap_id in ("C15", "C18"):
        stmt = select(OutboundAction.status, func.count()).where(OutboundAction.client_id == client_id)
        if cap_id == "C15":
            stmt = stmt.where(OutboundAction.capability_id == "C15")
        st = Counter(dict(session.execute(stmt.group_by(OutboundAction.status)).all()))
        pos, neg = st.get("approved", 0), st.get("rejected", 0)
        m.update({"drafted": sum(st.values()), "approved": pos, "rejected": neg, "pending": st.get("pending_approval", 0),
                  "cancelled": st.get("cancelled", 0), "approval_rate": _rate(pos, neg)})
        if cap_id == "C18":
            sent = _count(session, select(OutboundAction.id).where(OutboundAction.client_id == client_id,
                                                                   OutboundAction.delivery_status == "sent"))
            m["sent"] = sent  # always 0 in this build: there is no delivery channel
        else:
            # Response rate: approved RFQ reminders followed by a quote from that supplier
            rem = list(session.execute(select(OutboundAction).where(
                OutboundAction.client_id == client_id, OutboundAction.purpose == "rfq_reminder",
                OutboundAction.status == "approved")).scalars())
            answered = sum(1 for a in rem if session.execute(select(RfqQuote.id).where(
                RfqQuote.rfq_id == a.related_id, RfqQuote.supplier_id == a.supplier_id,
                RfqQuote.created_at > a.decided_at)).first())
            m.update({"reminders_approved": len(rem), "reminders_answered": answered,
                      "reminder_response_rate": round(answered / len(rem), 3) if rem else None})
    elif cap_id == "C16":
        st = Counter(dict(session.execute(select(SupplierDocument.status, func.count()).where(
            SupplierDocument.client_id == client_id).group_by(SupplierDocument.status)).all()))
        pos, neg = st.get("verified", 0), st.get("rejected", 0)
        asked = sum(st.get(k, 0) for k in ("requested", "received", "verified", "rejected"))
        m.update({**{k: st.get(k, 0) for k in ("missing", "requested", "received", "verified", "rejected")},
                  "supplier_response_rate": round((asked - st.get("requested", 0)) / asked, 3) if asked else None})
    elif cap_id == "C17":
        rows = list(session.execute(select(Alert).where(Alert.client_id == client_id)).scalars())
        pos, neg = sum(a.status == "acted" for a in rows), sum(a.status == "dismissed" for a in rows)
        by_rule: dict[str, dict[str, int]] = {}
        for a in rows:
            r = by_rule.setdefault(a.rule, {"raised": 0, "acted": 0, "dismissed": 0})
            r["raised"] += 1
            if a.status in ("acted", "dismissed"):
                r[a.status] += 1
        m.update({"alerts": sum(a.kind == "alert" for a in rows), "opportunities": sum(a.kind == "opportunity" for a in rows),
                  "acted": pos, "dismissed": neg, "alert_precision": _rate(pos, neg), "by_condition": by_rule,
                  "opportunity_value_acted": sum(a.value_estimate or 0 for a in rows
                                                 if a.kind == "opportunity" and a.status == "acted")})
    else:
        measured = False
    return {"metrics": m, "feedback": {"positive": pos, "negative": neg, "rate": _rate(pos, neg)}, "measured": measured}


def report(session: Session, dep: ClientDeployment) -> dict[str, Any]:
    caps = []
    for c in dep.capabilities:
        res = capability_metrics(session, dep.client_id, dep, c["id"])
        caps.append({"id": c["id"], "name": c["name"], "tier": c["tier"], "rule": c.get("rule"),
                     "source": c.get("source", "rules"), "status": c.get("status"), **res})
    rules: dict[str, dict[str, Any]] = {}
    for c in caps:
        key = c["rule"] or ("llm_review" if c["source"] == "llm_review" else "built-in")
        r = rules.setdefault(key, {"rule": key, "capabilities": [], "positive": 0, "negative": 0})
        r["capabilities"].append(c["id"])
        r["positive"] += c["feedback"]["positive"]
        r["negative"] += c["feedback"]["negative"]
    for r in rules.values():
        r["rate"] = _rate(r["positive"], r["negative"])
        r["evidence"] = r["positive"] + r["negative"]
    c11 = next((c for c in caps if c["id"] == "C11"), None)
    headline = {
        "annual_savings_found": c11["metrics"]["annual_savings_found"] if c11 else None,
        "currency": next((s["currency"] for s in c11["metrics"]["savings"] if s["currency"]), None) if c11 else None,
        "alert_precision": _rate(sum(c["feedback"]["positive"] for c in caps if c["id"] in ("C12", "C17")),
                                 sum(c["feedback"]["negative"] for c in caps if c["id"] in ("C12", "C17"))),
        "supplier_response_rate": next((c["metrics"].get("supplier_response_rate") for c in caps if c["id"] == "C10"), None),
        "agent_outputs_accepted": sum(c["feedback"]["positive"] for c in caps if c["id"] in AGENT_OF),
        "agent_outputs_rejected": sum(c["feedback"]["negative"] for c in caps if c["id"] in AGENT_OF),
        "outbound_sent": 0,
    }
    return {"client_id": dep.client_id, "deployment_id": dep.id, "deployment_version": dep.version,
            "ruleset_version": dep.ruleset_version, "computed_at": C.now().isoformat(), "headline": headline,
            "capabilities": caps, "rules": sorted(rules.values(), key=lambda r: (r["rule"][0] != "R", r["rule"]))}


def record(session: Session, dep: ClientDeployment, actor: str) -> OutcomeSnapshot:
    snap = OutcomeSnapshot(client_id=dep.client_id, deployment_id=dep.id, report=report(session, dep), recorded_by=actor)
    session.add(snap)
    session.flush()
    audit.record(session, actor=actor, actor_type="system" if actor.startswith("system:") else "user",
                 action="outcome.recorded", entity_type="outcome_snapshot", entity_id=snap.id,
                 after={"deployment_id": dep.id, "headline": snap.report["headline"]})
    return snap
