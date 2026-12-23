"""Conditional alerts and opportunities (C17): a price signal combined with supplier or quote conditions."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import Alert, LandedCostScenario, MonitorEvent, MonitorRule, RfqQuote
from iaes.data.serialise import snapshot
from iaes.procurement import common as C
from iaes.procurement.matching import score_suppliers

SYSTEM = "system:alerts"
EXPIRY_DAYS = 7


def _latest_comparisons(session: Session, client_id: str) -> dict[str, LandedCostScenario]:
    out: dict[str, LandedCostScenario] = {}
    for sc in session.execute(select(LandedCostScenario).where(LandedCostScenario.client_id == client_id)
                              .order_by(LandedCostScenario.created_at)).scalars():
        out[sc.commodity_code] = sc
    return out


def evaluate(session: Session, client_id: str, run_id: str | None = None) -> list[Alert]:
    dep = C.require_capability(session, client_id, "C17")
    _, data = C.client_profile(session, dep)
    now = C.now()
    events = list(session.execute(select(MonitorEvent, MonitorRule).join(MonitorRule, MonitorRule.id == MonitorEvent.rule_id)
                                  .where(MonitorEvent.client_id == client_id, MonitorEvent.status != "dismissed")).all())
    comps = _latest_comparisons(session, client_id)
    new: list[Alert] = []

    def raise_alert(**kw: Any) -> None:
        dup = session.execute(select(Alert).where(Alert.client_id == client_id,
                                                  Alert.dedupe_key == kw["dedupe_key"])).scalar_one_or_none()
        if dup:
            return
        refs = kw.pop("refs")
        a = Alert(client_id=client_id, surveillance_run_id=run_id, **kw)
        session.add(a)
        session.flush()
        provenance.record(session, entity_type="alert", entity_id=a.id, derived_from=refs,
                          transform=f"alerts.{a.rule}", transform_version="1.0")
        audit.record(session, actor=SYSTEM, actor_type="system", action=f"{a.kind}.raised", entity_type="alert",
                     entity_id=a.id, after=snapshot(a))
        new.append(a)

    for ev, rule in events:
        code = rule.commodity_code
        line = next((ln for ln in data.demand_lines if ln.commodity_code == code), None)
        if line is None:
            continue
        ev_ref = provenance.ref("monitor_event", ev.id, ev.message)
        # 1. Market above target, and we hold a quote that lands below it -> opportunity
        sc = comps.get(code)
        best = next((r for r in sc.rows if r.get("rank") == 1), None) if sc else None
        if rule.kind == "above" and best and best["total"] < ev.value:
            q = session.get(RfqQuote, best["quote_id"]) if best.get("quote_id") else None
            valid = q is None or q.valid_until is None or q.valid_until > now
            if valid:
                qty = sc.summary.get("rfq_quantity") or line.annual_volume or 0
                saving = round((ev.value - best["total"]) * qty, 0)
                raise_alert(kind="opportunity", rule="above_target_cheaper_quote", commodity_code=code,
                            title=f"{code}: {best['label']} lands {ev.value - best['total']:.2f} {sc.currency}/t below "
                                  f"the {rule.region} market",
                            body=(f"{ev.message}. The best option in '{sc.name}' lands at {best['total']:.2f} "
                                  f"{sc.currency}/t delivered to {sc.destination}"
                                  + (f", quote valid until {q.valid_until.date().isoformat()}" if q and q.valid_until else "")
                                  + f". On {qty:,.0f} t that is about {saving:,.0f} {sc.currency} below the market price."),
                            conditions=[{"condition": "market price above client target", "ref": f"monitor_event:{ev.id}"},
                                        {"condition": "ranked quote lands below that price", "ref": f"landed_cost_scenario:{sc.id}"},
                                        {"condition": "quote still valid", "ref": f"rfq_quote:{best.get('quote_id')}"}],
                            value_estimate=saving, currency=sc.currency,
                            dedupe_key=f"opp:{ev.id}:{sc.id}",
                            refs=[ev_ref, provenance.ref("landed_cost_scenario", sc.id, sc.name),
                                  *([provenance.ref("rfq_quote", q.id)] if q else [])])
        # 2. Price signal on a commodity with at most one eligible qualified supplier -> concentration alert
        ranked = score_suppliers(session, data, code)
        usable = [m for m in ranked if not m["excluded"] and m["status"] in ("approved", "qualified")]
        if len(usable) <= 1:
            names = ", ".join(m["name"] for m in usable) or "none"
            excluded = [f"{m['name']} ({m['excluded']})" for m in ranked if m["excluded"]]
            raise_alert(kind="alert", rule="price_signal_single_source", commodity_code=code,
                        title=f"{code}: price signal while only {len(usable)} qualified supplier is usable",
                        body=(f"{ev.message}. Qualified or approved suppliers that can be used: {names}."
                              + (f" Excluded: {'; '.join(excluded)}." if excluded else "")
                              + " Consider qualifying an alternative before the next order."),
                        conditions=[{"condition": "price event", "ref": f"monitor_event:{ev.id}"},
                                    {"condition": "at most one usable qualified supplier",
                                     "ref": ", ".join(m["citation"] for m in usable) or "none"}],
                        dedupe_key=f"single:{code}:{ev.id}",
                        refs=[ev_ref, *[provenance.ref("supplier", m["supplier_id"]) for m in ranked]])

    # 3. The best quote in a comparison expires soon
    for code, sc in comps.items():
        best = next((r for r in sc.rows if r.get("rank") == 1 and r.get("quote_id")), None)
        q = session.get(RfqQuote, best["quote_id"]) if best else None
        if q and q.valid_until and now < q.valid_until <= now + timedelta(days=EXPIRY_DAYS):
            raise_alert(kind="alert", rule="best_quote_expiring", commodity_code=code,
                        title=f"{code}: best quote ({best['label']}) expires {q.valid_until.date().isoformat()}",
                        body=f"The top-ranked option in '{sc.name}' ({best['total']:.2f} {sc.currency}/t) expires within "
                             f"{EXPIRY_DAYS} days. Decide, or ask for an extension.",
                        conditions=[{"condition": "ranked first", "ref": f"landed_cost_scenario:{sc.id}"},
                                    {"condition": f"expires within {EXPIRY_DAYS} days", "ref": f"rfq_quote:{q.id}"}],
                        dedupe_key=f"expiring:{q.id}",
                        refs=[provenance.ref("landed_cost_scenario", sc.id), provenance.ref("rfq_quote", q.id)])
    return new


def decide(session: Session, a: Alert, *, decision: str, actor: str, note: str | None) -> Alert:
    if decision not in ("act", "dismiss"):
        raise C.ProcurementError("Decision must be act or dismiss")
    if a.status != "open":
        raise C.ProcurementError(f"Alert is already {a.status}")
    if decision == "dismiss" and not (note and note.strip()):
        raise C.ProcurementError("Dismissing needs a note (it is used to measure alert precision)")
    before = snapshot(a)
    a.status = "acted" if decision == "act" else "dismissed"
    a.decided_by, a.decided_at, a.decision_note = actor, C.now(), note
    session.flush()
    audit.record(session, actor=actor, action=f"alert.{a.status}", entity_type="alert", entity_id=a.id,
                 before=before, after=snapshot(a), note=note)
    return a
