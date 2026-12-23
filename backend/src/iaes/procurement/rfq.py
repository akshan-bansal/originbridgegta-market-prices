"""RFQ generation and quote comparison (C10).

Drafting an RFQ never sends it. Dispatch goes through the approval inbox (M5), which needs a named
external-communications approver.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.ingestion.normalise import UNIT_KG
from iaes.data.models import Client, LandedCostScenario, Rfq, RfqQuote, Supplier
from iaes.data.serialise import snapshot
from iaes.procurement import common as C
from iaes.procurement import landed
from iaes.procurement.costing import INCOTERMS
from iaes.procurement.matching import score_suppliers

PERIODS = {"weekly": 52, "monthly": 12, "quarterly": 4, "annual": 1, "spot": 1, "ad_hoc": 1}


def create(session: Session, client_id: str, *, commodity: str, actor: str, quantity: float | None = None,
           destination: str | None = None, incoterms: list[str] | None = None,
           delivery_start: datetime | None = None, delivery_end: datetime | None = None,
           response_due: datetime | None = None, supplier_ids: list[str] | None = None) -> Rfq:
    dep = C.require_capability(session, client_id, "C10")
    prof, data = C.client_profile(session, dep)
    line = C.demand_line(data, commodity)
    client = session.get(Client, client_id)
    assert client is not None
    if quantity is None:
        if not line.annual_volume:
            raise C.ProcurementError("Quantity is required: the demand line has no annual volume")
        quantity = round(line.annual_volume / PERIODS.get(line.order_frequency or "annual", 1), 0)
    if quantity <= 0:
        raise C.ProcurementError("Quantity must be positive")
    destination = destination or (data.geography.destinations[0] if data.geography.destinations else None)
    if not destination:
        raise C.ProcurementError("Destination is required: the profile names none")
    terms = [t.upper() for t in (incoterms or data.commercial.incoterms or ["FCA"])]
    bad = [t for t in terms if t not in INCOTERMS]
    if bad:
        raise C.ProcurementError(f"Unknown Incoterm(s): {', '.join(bad)}")
    today = C.now().replace(hour=0, minute=0, second=0, microsecond=0)
    delivery_start = delivery_start or today + timedelta(days=30)
    delivery_end = delivery_end or delivery_start + timedelta(days=30)
    response_due = response_due or today + timedelta(days=10)
    if delivery_end < delivery_start:
        raise C.ProcurementError("Delivery window ends before it starts")

    ranked = score_suppliers(session, data, commodity)
    if supplier_ids is None:
        supplier_ids = [m["supplier_id"] for m in ranked if not m["excluded"]]
    else:
        by_id = {m["supplier_id"]: m for m in ranked}
        for sid in supplier_ids:
            if sid not in by_id:
                raise C.ProcurementError(f"Supplier {sid} does not supply {commodity}")
            if by_id[sid]["excluded"]:
                raise C.ProcurementError(f"{by_id[sid]['name']} cannot be invited: {by_id[sid]['excluded']}")
    if not supplier_ids:
        raise C.ProcurementError(f"No eligible suppliers of {commodity} to invite")

    n = (session.execute(select(func.count()).select_from(Rfq).where(Rfq.client_id == client_id)).scalar() or 0) + 1
    reference = f"RFQ-{today:%Y%m}-{commodity}-{n:03d}"
    rfq = Rfq(client_id=client_id, profile_id=prof.id, reference=reference, commodity_code=commodity,
              spec=line.spec, hs_code=line.hs_code, quantity=quantity, unit=line.unit or "t", destination=destination,
              incoterms=terms, currency=C.target_currency(data), payment_terms=data.commercial.payment_terms,
              delivery_start=delivery_start, delivery_end=delivery_end, response_due=response_due,
              required_certifications=list(data.compliance.certifications), invited_supplier_ids=supplier_ids,
              document="", status="draft", created_by=actor)
    approvers = data.authority.external_comms_approvers
    rfq.document = render(rfq, client.name, line.commodity_name or commodity, approvers)
    session.add(rfq)
    session.flush()
    provenance.record(session, entity_type="rfq", entity_id=rfq.id,
                      derived_from=[provenance.ref("demand_profile", prof.id, f"{commodity} demand line"),
                                    provenance.ref("client_deployment", dep.id, "C10 config"),
                                    *[provenance.ref("supplier", s) for s in supplier_ids]],
                      transform="procurement.rfq.draft", transform_version="1.0",
                      details={"quantity_basis": "given" if quantity and line.annual_volume is None else
                               f"annual volume / {line.order_frequency or 'annual'} periods",
                               **_demand_note(session, client_id, dep, commodity, destination)})
    audit.record(session, actor=actor, action="rfq.drafted", entity_type="rfq", entity_id=rfq.id,
                 after={k: v for k, v in snapshot(rfq).items() if k != "document"},
                 note="Draft only: nothing was sent")
    return rfq


def render(rfq: Rfq, buyer: str, commodity_name: str, approvers: list[str]) -> str:
    d = lambda x: x.date().isoformat() if x else "to be agreed"  # noqa: E731
    lines = [
        f"REQUEST FOR QUOTATION {rfq.reference}",
        "",
        f"Buyer: {buyer}",
        f"Product: {commodity_name}" + (f" ({rfq.spec})" if rfq.spec else ""),
        f"HS code: {rfq.hs_code or 'to be confirmed'}",
        f"Quantity: {rfq.quantity:,.0f} {rfq.unit}",
        f"Delivery to: {rfq.destination}",
        f"Delivery window: {d(rfq.delivery_start)} to {d(rfq.delivery_end)}",
        f"Incoterms requested (2020): {', '.join(rfq.incoterms)}",
        f"Payment terms: {rfq.payment_terms or 'please propose'}",
        f"Quote currency: {rfq.currency} preferred; USD accepted",
    ]
    if rfq.required_certifications:
        lines.append(f"Required certifications: {', '.join(rfq.required_certifications)}")
    lines += [
        "",
        "Please quote, per tonne:",
        "  1. Price, currency and Incoterm with named place",
        "  2. Origin (country, plant) and loading port or rail origin",
        "  3. Freight to the delivery point, if not included in the price",
        "  4. Quantity you can supply in the window, and lead time",
        "  5. Payment terms and quote validity",
        "  6. Certificate of analysis and certificate of origin availability",
        "",
        f"Responses due by {d(rfq.response_due)}.",
        "",
        "--",
        "DRAFT: not sent. Dispatch needs approval from a named external-communications approver"
        + (f" ({', '.join(approvers)})" if approvers else "") + ".",
    ]
    return "\n".join(lines)


def add_quote(session: Session, rfq: Rfq, *, actor: str, **q: Any) -> RfqQuote:
    sup = session.get(Supplier, q["supplier_id"])
    if sup is None:
        raise LookupError(f"Supplier {q['supplier_id']} not found")
    if rfq.status == "closed":
        raise C.ProcurementError("RFQ is closed")
    if q["price"] <= 0:
        raise C.ProcurementError("Price must be positive")
    unit = q.get("unit") or "t"
    if unit not in UNIT_KG:
        raise C.ProcurementError(f"Unknown unit '{unit}'")
    term = q["incoterm"].upper()
    if term not in INCOTERMS:
        raise C.ProcurementError(f"Unknown Incoterm '{q['incoterm']}'")
    quote = RfqQuote(rfq_id=rfq.id, supplier_id=sup.id, price=q["price"], currency=q["currency"].upper(), unit=unit,
                     incoterm=term, origin_country=(q.get("origin_country") or sup.country or "").upper(),
                     named_place=q.get("named_place"), quantity=q.get("quantity"), payment_days=q.get("payment_days"),
                     lead_time_days=q.get("lead_time_days"), valid_until=q.get("valid_until"),
                     freight_per_t=q.get("freight_per_t"), notes=q.get("notes"), source=q["source"],
                     entered_by=actor)
    if not quote.origin_country:
        raise C.ProcurementError("Origin country is required")
    session.add(quote)
    session.flush()
    provenance.record(session, entity_type="rfq_quote", entity_id=quote.id,
                      derived_from=[provenance.ref("rfq", rfq.id, rfq.reference),
                                    provenance.ref("supplier", sup.id, sup.legal_name),
                                    provenance.ref("source", q["source"])],
                      transform="procurement.quote.entered", transform_version="1.0")
    audit.record(session, actor=actor, action="rfq.quote_recorded", entity_type="rfq_quote", entity_id=quote.id,
                 after=snapshot(quote))
    return quote


def quotes(session: Session, rfq_id: str) -> list[RfqQuote]:
    return list(session.execute(select(RfqQuote).where(RfqQuote.rfq_id == rfq_id)
                                .order_by(RfqQuote.created_at)).scalars())


def compare(session: Session, rfq: Rfq, actor: str) -> LandedCostScenario:
    """Normalise every quote to a delivered cost per tonne in the client's currency, flag issues and rank."""
    qs = quotes(session, rfq.id)
    if not qs:
        raise C.ProcurementError("No quotes recorded for this RFQ yet")
    now = C.now()
    options = []
    for q in qs:
        sup = session.get(Supplier, q.supplier_id)
        assert sup is not None
        flags: list[str] = []
        if q.valid_until and q.valid_until < now:
            flags.append(f"Quote expired {q.valid_until.date().isoformat()}")
        if q.quantity is not None and q.quantity < rfq.quantity:
            flags.append(f"Partial quantity: {q.quantity:,.0f} of {rfq.quantity:,.0f} {rfq.unit}")
        if q.incoterm not in rfq.incoterms:
            flags.append(f"Incoterm {q.incoterm} not among those requested ({', '.join(rfq.incoterms)})")
        missing = [c for c in rfq.required_certifications if c not in (sup.certifications or [])]
        if missing:
            flags.append(f"Missing certifications: {', '.join(missing)}")
        if sup.status == "blocked":
            flags.append("Supplier blocked: excluded from ranking")
        if rfq.delivery_end and q.lead_time_days is not None and \
                rfq.created_at + timedelta(days=q.lead_time_days) > rfq.delivery_end:
            flags.append(f"Lead time {q.lead_time_days} days misses the delivery window")
        options.append(landed.Option(label=sup.legal_name, price=q.price, currency=q.currency, incoterm=q.incoterm,
                                     origin=q.origin_country, unit=q.unit, supplier_id=sup.id, quote_id=q.id,
                                     freight_per_t=q.freight_per_t, payment_days=q.payment_days,
                                     lead_time_days=q.lead_time_days, flags=flags))
    sc = landed.build_scenario(session, client_id=rfq.client_id, kind="rfq_comparison",
                               name=f"{rfq.reference} quote comparison", commodity=rfq.commodity_code,
                               destination=rfq.destination, options=options, actor=actor, rfq_id=rfq.id,
                               extra_refs=[provenance.ref("rfq", rfq.id, rfq.reference)])
    sc.summary = {**sc.summary, "rfq_quantity": rfq.quantity,
                  "rfq_cost_best": round(sc.summary["best_total"] * rfq.quantity, 0) if sc.summary["best_total"] else None}
    return sc


def _demand_note(session: Session, client_id: str, dep: Any, commodity: str, destination: str) -> dict[str, Any]:
    """C19 feeds C10: record the demand outlook behind the RFQ's timing (internal only, never in the RFQ text)."""
    if not any(c["id"] == "C19" for c in dep.capabilities):
        return {}
    from iaes.procurement import demand

    o = demand.outlook(session, commodity, client_id=client_id, regions=demand.regions_for(session, client_id))
    region = C.destination_province(destination)
    line = demand.outlook_line(o, region)
    return {"demand_outlook": line, "demand_outlook_region": region} if line else {}
