"""Supplier qualification dossiers (C9): everything we know about a supplier, against one client's requirements."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import AgentTask, Rfq, RfqQuote, Supplier, SupplierDossier
from iaes.data.serialise import snapshot
from iaes.procurement import common as C

# Documents normally collected to qualify a fertiliser supplier (C16 collects them in M5).
BASE_DOCUMENTS = ["Certificate of incorporation", "Product specification sheet", "Safety data sheet (SDS)",
                  "Certificate of analysis (sample lot)", "Bank reference"]


def build(session: Session, client_id: str, supplier_id: str, actor: str) -> SupplierDossier:
    dep = C.require_capability(session, client_id, "C9")
    sup = session.get(Supplier, supplier_id)
    if sup is None:
        raise LookupError(f"Supplier {supplier_id} not found")
    _, data = C.client_profile(session, dep)
    refs: list[dict[str, Any]] = [provenance.ref("supplier", sup.id, sup.legal_name),
                                  provenance.ref("demand_profile", dep.profile_id, "client requirements")]
    lines = [ln for ln in data.demand_lines if ln.commodity_code in (sup.commodity_codes or [])]
    if not lines:
        raise C.ProcurementError(f"{sup.legal_name} does not supply any of the client's commodities")

    # Certifications against the client's requirements
    required = list(data.compliance.certifications)
    held = list(sup.certifications or [])
    missing = [c for c in required if c not in held]

    # Compliance and tariffs for this origin
    info = C.origin_info(sup.country or "")
    compliance = {
        "origin": sup.country, "sanctions_status": info.get("sanctions_status", "unknown"),
        "trade_agreement": info.get("trade_agreement"), "notes": info.get("notes", []),
        "tariffs": [{"commodity": ln.commodity_code, "hs_code": ln.hs_code,
                     "rate_pct": C.duty(sup.country or "", ln.hs_code)[0],
                     "basis": C.duty(sup.country or "", ln.hs_code)[1]} for ln in lines],
        "client_excluded_origin": (sup.country in data.geography.excluded_origins) if sup.country else False,
        "source": C.reference("compliance")["dataset"],
    }
    refs.append(C.ref_link("compliance", f"origin {sup.country}"))

    # Risk rating with reasons
    risk_reasons: list[str] = []
    if compliance["sanctions_status"] == "restricted":
        risk_reasons.append(f"origin {sup.country} is sanctioned")
    if compliance["client_excluded_origin"]:
        risk_reasons.append(f"client excludes origin {sup.country}")
    risk_reasons += [f"flag: {f}" for f in sup.risk_flags or []]
    if compliance["sanctions_status"] == "unknown":
        risk_reasons.append("no compliance reference for this origin")
    if sup.status == "prospect":
        risk_reasons.append("not yet qualified (prospect)")
    level = ("high" if compliance["sanctions_status"] == "restricted" or compliance["client_excluded_origin"]
             or sup.status == "blocked" else "medium" if risk_reasons else "low")

    # Quote history from this client's RFQs, and the local market benchmark per commodity
    quotes = list(session.execute(select(RfqQuote, Rfq).join(Rfq, Rfq.id == RfqQuote.rfq_id)
                                  .where(Rfq.client_id == client_id, RfqQuote.supplier_id == sup.id)
                                  .order_by(RfqQuote.created_at)).all())
    quote_rows = []
    for q, rfq in quotes:
        quote_rows.append({"rfq": rfq.reference, "rfq_id": rfq.id, "quote_id": q.id, "commodity": rfq.commodity_code,
                           "price": q.price, "currency": q.currency, "unit": q.unit, "incoterm": q.incoterm,
                           "named_place": q.named_place, "valid_until": q.valid_until.isoformat() if q.valid_until else None,
                           "received": q.created_at.isoformat(), "source": q.source})
        refs.append(provenance.ref("rfq_quote", q.id, f"{rfq.reference} {q.price} {q.currency}/{q.unit} {q.incoterm}"))
    market = []
    for ln in lines:
        for prov in data.geography.provinces:
            o = C.benchmark(session, ln.commodity_code, prov)
            if o:
                market.append({"commodity": ln.commodity_code, "region": prov, "value": o.value, "currency": o.currency,
                               "unit": o.unit, "observed_at": o.observed_at.isoformat(), "observation_id": o.id})
                refs.append(provenance.ref("observation", o.id, C.obs_label(o)))

    # Logistics to the client's destinations
    logistics = []
    for dest in data.geography.destinations:
        ln = C.lane(sup.country or "", dest)
        if ln:
            logistics.append({"destination": dest, "mode": ln["mode"], "transit_days": ln["transit_days"],
                              "freight_per_t": ln["freight_per_t"], "freight_currency": ln["freight_currency"]})
    if logistics:
        refs.append(C.ref_link("lanes", f"lanes from {sup.country}"))

    # Approved agent findings that cite this supplier
    findings = []
    tasks = session.execute(select(AgentTask).where(AgentTask.client_id == client_id, AgentTask.status == "approved",
                                                    AgentTask.agent.in_(["supplier", "compliance"]))).scalars()
    cite = f"supplier:{sup.id}"
    for t in tasks:
        for f in (t.output or {}).get("findings", []):
            if cite in f.get("evidence", []):
                findings.append({"agent": t.agent, "task_id": t.id, "statement": f["statement"],
                                 "confidence": f.get("confidence"), "approved_by": t.decided_by})
                ref = provenance.ref("agent_task", t.id, f"{t.agent} agent, approved by {t.decided_by}")
                if ref not in refs:
                    refs.append(ref)

    documents = [{"name": d, "status": "not collected"} for d in BASE_DOCUMENTS]
    documents += [{"name": f"Certificate: {c}", "status": "claimed by supplier" if c in held else "missing"}
                  for c in required]
    if sup.country and sup.country != data.geography.destination_country:
        documents.append({"name": "Certificate of origin", "status": "not collected"})

    questions: list[str] = []
    if not sup.contacts:
        questions.append("No contact on file: who handles sales and compliance?")
    if missing:
        questions.append(f"Can the supplier provide {', '.join(missing)}?")
    if not quote_rows:
        questions.append("No quote yet: include in the next RFQ?")

    if level == "high":
        rec, why = "do_not_source", "; ".join(r for r in risk_reasons if "sanction" in r or "exclude" in r) or "high risk"
    elif missing or sup.status == "prospect":
        rec, why = "needs_documents", "collect documents and certifications before qualifying"
    else:
        rec, why = "ready", "meets the client's requirements on the data we hold"

    content = {
        "supplier": {"id": sup.id, "legal_name": sup.legal_name, "country": sup.country, "province": sup.province,
                     "status": sup.status, "contacts": sup.contacts, "commodities": sup.commodity_codes},
        "client_requirements": {"commodities": [ln.commodity_code for ln in lines], "certifications": required,
                                "excluded_origins": data.geography.excluded_origins},
        "certifications": {"held": held, "required": required, "missing": missing},
        "compliance": compliance,
        "risk": {"level": level, "reasons": risk_reasons},
        "quotes": quote_rows, "market_benchmarks": market, "logistics": logistics,
        "agent_findings": findings, "documents": documents, "open_questions": questions,
        "recommendation": {"decision": rec, "why": why},
        "inputs": refs,
    }
    version = (session.execute(select(func.max(SupplierDossier.version)).where(
        SupplierDossier.client_id == client_id, SupplierDossier.supplier_id == sup.id)).scalar() or 0) + 1
    dossier = SupplierDossier(client_id=client_id, supplier_id=sup.id, version=version, content=content,
                              recommendation=rec, created_by=actor)
    session.add(dossier)
    session.flush()
    provenance.record(session, entity_type="supplier_dossier", entity_id=dossier.id, derived_from=refs,
                      transform="procurement.dossier", transform_version="1.0",
                      details={"recommendation": rec, "risk": level})
    audit.record(session, actor=actor, action="dossier.created", entity_type="supplier_dossier",
                 entity_id=dossier.id, after={k: v for k, v in snapshot(dossier).items() if k != "content"})
    return dossier
