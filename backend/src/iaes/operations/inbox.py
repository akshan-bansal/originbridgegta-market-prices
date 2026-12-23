"""Approval inbox (C18): every outbound message, RFQ dispatch, PO or payment waits for a named approver."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import ClientDeployment, LandedCostScenario, OutboundAction, Rfq, RfqQuote, Supplier
from iaes.data.serialise import snapshot
from iaes.procurement import common as C

KINDS = {"message": "external_comms", "rfq_dispatch": "external_comms",
         "purchase_order": "transactions", "payment": "transactions"}
# There is deliberately no delivery channel. Approval records the decision; nothing is transmitted.
HELD = "held: no delivery channel in this build"


class InboxError(C.ProcurementError):
    pass


def approvers_for(dep: ClientDeployment, group: str, amount: float | None = None, currency: str | None = None,
                  session: Session | None = None) -> tuple[list[str], str | None]:
    """Who may approve, from the deployment's approval rules. Transactions over a spend threshold need the
    threshold's approvers. Returns (approvers, reason)."""
    rules = dep.approval_rules or {}
    names = list(rules.get(group) or [])
    reason = None
    if group == "transactions" and amount is not None and session is not None:
        for t in sorted(rules.get("spend_thresholds") or [], key=lambda t: -t["over"]):
            amt = amount
            if currency and t.get("currency") and currency != t["currency"]:
                amt = amount * C.fx_rate(session, currency, t["currency"])[0]
            if amt > t["over"]:
                names = list(t["approvers"])
                reason = f"amount {amt:,.0f} {t.get('currency', '')} is over the {t['over']:,.0f} threshold"
                break
    return names, reason


def queue(session: Session, *, client_id: str, kind: str, capability_id: str, purpose: str, subject: str, body: str,
          recipients: list[str], drafted_by: str, related: tuple[str, str] | None = None,
          supplier_id: str | None = None, amount: float | None = None, currency: str | None = None,
          run_id: str | None = None, inputs: list[dict[str, Any]] | None = None) -> tuple[OutboundAction, bool]:
    """Queue an outbound item for approval. Returns (action, created); a pending duplicate is returned as is."""
    if kind not in KINDS:
        raise InboxError(f"Unknown outbound kind {kind}")
    dep = C.require_capability(session, client_id, "C18")
    related_type, related_id = related or (None, None)
    dup = session.execute(select(OutboundAction).where(
        OutboundAction.client_id == client_id, OutboundAction.purpose == purpose,
        OutboundAction.related_id == related_id, OutboundAction.supplier_id == supplier_id,
        OutboundAction.status == "pending_approval")).scalars().first()
    if dup:
        return dup, False
    group = KINDS[kind]
    names, why = approvers_for(dep, group, amount, currency, session)
    if not names:
        raise InboxError(f"No {group.replace('_', ' ')} approvers are named in the deployment: nothing can be queued")
    act = OutboundAction(client_id=client_id, kind=kind, capability_id=capability_id, purpose=purpose,
                         subject=subject, body=body, recipients=recipients, related_type=related_type,
                         related_id=related_id, supplier_id=supplier_id, amount=amount, currency=currency,
                         approver_group=group, allowed_approvers=names, drafted_by=drafted_by,
                         surveillance_run_id=run_id)
    session.add(act)
    session.flush()
    refs = list(inputs or [])
    if related_id:
        refs.insert(0, provenance.ref(related_type or "entity", related_id))
    refs.append(provenance.ref("client_deployment", dep.id, f"approval rules ({group})"))
    provenance.record(session, entity_type="outbound_action", entity_id=act.id, derived_from=refs,
                      transform=f"operations.draft.{purpose}", transform_version="1.0",
                      details={"approvers": names, **({"threshold": why} if why else {})})
    audit.record(session, actor=drafted_by, actor_type=_actor_type(drafted_by),
                 action="outbound.queued", entity_type="outbound_action", entity_id=act.id, after=snapshot(act),
                 note=f"Waiting for approval by one of: {', '.join(names)}" + (f" ({why})" if why else ""))
    return act, True


def _actor_type(actor: str) -> str:
    return "system" if actor.startswith("system:") else "agent" if actor.startswith("agent:") else "user"


def decide(session: Session, act: OutboundAction, *, decision: str, actor: str, note: str | None) -> OutboundAction:
    if act.status != "pending_approval":
        raise InboxError(f"Item is already {act.status}")
    if decision == "cancel":
        if actor != act.drafted_by:
            raise InboxError("Only the person who drafted an item can cancel it")
    elif decision in ("approve", "reject"):
        if actor.lower() not in {a.lower() for a in act.allowed_approvers}:
            raise InboxError(f"{actor} is not a named approver for this item ({', '.join(act.allowed_approvers)})")
        if actor == act.drafted_by:
            raise InboxError("The drafter cannot approve their own item")
        if decision == "reject" and not (note and note.strip()):
            raise InboxError("Rejecting needs a note")
    else:
        raise InboxError("Decision must be approve, reject or cancel")
    before = snapshot(act)
    act.status = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}[decision]
    act.decided_by, act.decided_at, act.decision_note = actor, C.now(), note
    if act.status == "approved":
        act.delivery_status = HELD
    _side_effects(session, act)
    session.flush()
    audit.record(session, actor=actor, action=f"outbound.{act.status}", entity_type="outbound_action",
                 entity_id=act.id, before=before, after=snapshot(act), note=note)
    return act


def _side_effects(session: Session, act: OutboundAction) -> None:
    """Internal state that follows a decision. None of it contacts anyone."""
    if act.kind == "rfq_dispatch" and act.related_id:
        rfq = session.get(Rfq, act.related_id)
        if rfq is not None:
            rfq.status = {"approved": "dispatch_approved", "rejected": "draft", "cancelled": "draft"}[act.status]
    if act.purpose == "document_request" and act.status == "approved":
        from iaes.operations.documents import mark_requested
        mark_requested(session, act)


# --------------------------------------------------------------------------- generators of outbound items


def dispatch_rfq(session: Session, rfq: Rfq, actor: str) -> list[OutboundAction]:
    """Queue the RFQ for dispatch: one item per invited supplier. Nothing is sent."""
    if rfq.status not in ("draft",):
        raise InboxError(f"RFQ is {rfq.status}; only a draft can be queued for dispatch")
    out = []
    for sid in rfq.invited_supplier_ids:
        sup = session.get(Supplier, sid)
        assert sup is not None
        act, _ = queue(session, client_id=rfq.client_id, kind="rfq_dispatch", capability_id="C10",
                       purpose="rfq_dispatch", subject=f"{rfq.reference}: request for quotation",
                       body=rfq.document, recipients=_emails(sup), drafted_by=actor, related=("rfq", rfq.id),
                       supplier_id=sup.id)
        out.append(act)
    rfq.status = "dispatch_pending"
    session.flush()
    return out


def draft_purchase_order(session: Session, scenario: LandedCostScenario, quote_id: str, actor: str) -> OutboundAction:
    q = session.get(RfqQuote, quote_id)
    row = next((r for r in scenario.rows if r.get("quote_id") == quote_id), None)
    if q is None or row is None:
        raise LookupError(f"Quote {quote_id} is not in this comparison")
    if not row["eligible"]:
        raise InboxError("This option is not eligible: " + "; ".join(row["flags"]))
    rfq = session.get(Rfq, q.rfq_id)
    sup = session.get(Supplier, q.supplier_id)
    assert rfq is not None and sup is not None
    qty = min(q.quantity or rfq.quantity, rfq.quantity)
    amount = round(q.price * qty, 2)
    body = "\n".join([
        f"PURCHASE ORDER (draft) against {rfq.reference}",
        f"Supplier: {sup.legal_name}",
        f"Product: {rfq.commodity_code} {rfq.spec or ''}".strip(),
        f"Quantity: {qty:,.0f} {rfq.unit}",
        f"Price: {q.price:,.2f} {q.currency}/{q.unit} {q.incoterm} {q.named_place or ''}".strip(),
        f"Order value: {amount:,.2f} {q.currency}",
        f"Delivery to: {rfq.destination}",
        f"Payment terms: {q.payment_days} days" if q.payment_days is not None else f"Payment terms: {rfq.payment_terms}",
        f"Expected landed cost: {row['total']:,.2f} {scenario.currency}/t (comparison {scenario.id[:8]})",
        "", "DRAFT: not issued. Needs approval from a named transactions approver.",
    ])
    act, _ = queue(session, client_id=scenario.client_id, kind="purchase_order", capability_id="C10",
                   purpose="purchase_order", subject=f"PO draft: {sup.legal_name}, {qty:,.0f} {rfq.unit} {rfq.commodity_code}",
                   body=body, recipients=_emails(sup), drafted_by=actor, related=("rfq_quote", q.id),
                   supplier_id=sup.id, amount=amount, currency=q.currency,
                   inputs=[provenance.ref("landed_cost_scenario", scenario.id, "comparison")])
    return act


def _emails(sup: Supplier) -> list[str]:
    return [c["email"] for c in (sup.contacts or []) if isinstance(c, dict) and c.get("email")]
