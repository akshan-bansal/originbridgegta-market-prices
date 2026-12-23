"""Supplier follow-ups (C15): drafted reminders and information chases. Queued for approval; never sent."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import provenance
from iaes.data.models import LandedCostScenario, OutboundAction, Rfq, RfqQuote, Supplier, SupplierDossier
from iaes.operations import inbox
from iaes.procurement import common as C

EXPIRY_WINDOW_DAYS = 7


def draft_all(session: Session, client_id: str, actor: str, run_id: str | None = None) -> list[OutboundAction]:
    C.require_capability(session, client_id, "C15")
    created: list[OutboundAction] = []
    for fn in (_rfq_reminders, _validity_extensions, _information_chases):
        for act, new in fn(session, client_id, actor, run_id):
            if new:
                created.append(act)
    return created


def _rfq_reminders(session: Session, client_id: str, actor: str, run_id: str | None):
    """Invited suppliers who have not quoted by the response date of a dispatched RFQ."""
    now = C.now()
    rfqs = session.execute(select(Rfq).where(Rfq.client_id == client_id, Rfq.status == "dispatch_approved")).scalars()
    for rfq in rfqs:
        if not rfq.response_due or rfq.response_due > now:
            continue
        quoted = {q.supplier_id for q in session.execute(select(RfqQuote).where(RfqQuote.rfq_id == rfq.id)).scalars()}
        for sid in rfq.invited_supplier_ids:
            if sid in quoted:
                continue
            sup = session.get(Supplier, sid)
            assert sup is not None
            body = (f"Dear {sup.legal_name} team,\n\nWe have not yet received your quotation for {rfq.reference} "
                    f"({rfq.quantity:,.0f} {rfq.unit} {rfq.commodity_code} to {rfq.destination}), which was due on "
                    f"{rfq.response_due.date().isoformat()}. Could you let us know if you intend to quote?\n\n"
                    "DRAFT: not sent. Needs approval from a named external-communications approver.")
            yield inbox.queue(session, client_id=client_id, kind="message", capability_id="C15", purpose="rfq_reminder",
                              subject=f"Reminder: {rfq.reference} quotation", body=body, recipients=inbox._emails(sup),
                              drafted_by=actor, related=("rfq", rfq.id), supplier_id=sid, run_id=run_id)


def _validity_extensions(session: Session, client_id: str, actor: str, run_id: str | None):
    """The best-ranked quote in a comparison is about to expire: ask to extend it."""
    now = C.now()
    seen: set[str] = set()
    scenarios = session.execute(select(LandedCostScenario).where(LandedCostScenario.client_id == client_id,
                                                                 LandedCostScenario.kind == "rfq_comparison")
                                .order_by(LandedCostScenario.created_at.desc())).scalars()
    for sc in scenarios:
        if sc.rfq_id in seen:
            continue  # only the latest comparison per RFQ
        seen.add(sc.rfq_id)
        best = next((r for r in sc.rows if r.get("rank") == 1 and r.get("quote_id")), None)
        if not best:
            continue
        q = session.get(RfqQuote, best["quote_id"])
        if q is None or q.valid_until is None or not (now < q.valid_until <= now + timedelta(days=EXPIRY_WINDOW_DAYS)):
            continue
        sup = session.get(Supplier, q.supplier_id)
        rfq = session.get(Rfq, q.rfq_id)
        assert sup is not None and rfq is not None
        body = (f"Dear {sup.legal_name} team,\n\nThank you for your offer on {rfq.reference} at {q.price:,.2f} "
                f"{q.currency}/{q.unit} {q.incoterm}. It is valid until {q.valid_until.date().isoformat()}. "
                "Could you extend its validity by 14 days while we complete our review?\n\n"
                "DRAFT: not sent. Needs approval from a named external-communications approver.")
        yield inbox.queue(session, client_id=client_id, kind="message", capability_id="C15",
                          purpose="validity_extension", subject=f"{rfq.reference}: request to extend quote validity",
                          body=body, recipients=inbox._emails(sup), drafted_by=actor, related=("rfq_quote", q.id),
                          supplier_id=sup.id, run_id=run_id,
                          inputs=[provenance.ref("landed_cost_scenario", sc.id, "ranked first")])


def _information_chases(session: Session, client_id: str, actor: str, run_id: str | None):
    """Suppliers whose latest dossier says documents or answers are needed. If document collection (C16) is
    enabled, it drafts those requests instead."""
    dep = C.approved_deployment(session, client_id)
    if dep and any(c["id"] == "C16" for c in dep.capabilities):
        return
    latest: dict[str, SupplierDossier] = {}
    for d in session.execute(select(SupplierDossier).where(SupplierDossier.client_id == client_id)
                             .order_by(SupplierDossier.version)).scalars():
        latest[d.supplier_id] = d
    for sid, d in latest.items():
        if d.recommendation != "needs_documents":
            continue
        sup = session.get(Supplier, sid)
        assert sup is not None
        missing = [x["name"] for x in d.content.get("documents", []) if x["status"] in ("not collected", "missing")]
        questions = [q for q in d.content.get("open_questions", []) if not q.startswith("No quote yet")]
        lines = [f"Dear {sup.legal_name} team,", "", "To move your qualification forward we need:"]
        lines += [f"  - {m}" for m in missing] + [f"  - {q}" for q in questions]
        lines += ["", "DRAFT: not sent. Needs approval from a named external-communications approver."]
        yield inbox.queue(session, client_id=client_id, kind="message", capability_id="C15",
                          purpose="information_chase", subject=f"Qualification information for {sup.legal_name}",
                          body="\n".join(lines), recipients=inbox._emails(sup), drafted_by=actor,
                          related=("supplier_dossier", d.id), supplier_id=sid, run_id=run_id)
