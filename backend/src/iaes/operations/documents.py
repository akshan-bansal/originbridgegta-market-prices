"""Document collection (C16): per-supplier checklists, drafted requests, and checks on returned documents."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import OutboundAction, Supplier, SupplierDocument, SupplierDossier
from iaes.data.serialise import snapshot
from iaes.operations import inbox
from iaes.procurement import common as C

ALLOWED = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".md"}
MAX_BYTES = 10 * 1024 * 1024
# Words we expect in a file name or text for each document type (a light plausibility check, not proof).
KEYWORDS = {"incorporation": ["incorporat", "registry", "registration"], "specification": ["spec"],
            "safety data": ["sds", "safety"], "analysis": ["analysis", "coa"], "bank": ["bank"],
            "origin": ["origin", "coo"], "iso": ["iso"]}


def checklist(session: Session, client_id: str, supplier_id: str, actor: str) -> list[SupplierDocument]:
    """Make sure the checklist rows exist, from the latest dossier for this supplier."""
    C.require_capability(session, client_id, "C16")
    dossier = session.execute(select(SupplierDossier).where(SupplierDossier.client_id == client_id,
                                                            SupplierDossier.supplier_id == supplier_id)
                              .order_by(SupplierDossier.version.desc())).scalars().first()
    if dossier is None:
        raise C.ProcurementError("Build a dossier for this supplier first: the checklist comes from it")
    existing = {d.name: d for d in _docs(session, client_id, supplier_id)}
    for item in dossier.content.get("documents", []):
        if item["name"] not in existing:
            doc = SupplierDocument(client_id=client_id, supplier_id=supplier_id, name=item["name"], status="missing")
            session.add(doc)
            session.flush()
            audit.record(session, actor=actor, actor_type=inbox._actor_type(actor), action="document.listed",
                         entity_type="supplier_document", entity_id=doc.id, after=snapshot(doc),
                         note=f"from dossier v{dossier.version}")
    return _docs(session, client_id, supplier_id)


def _docs(session: Session, client_id: str, supplier_id: str) -> list[SupplierDocument]:
    return list(session.execute(select(SupplierDocument).where(SupplierDocument.client_id == client_id,
                                                               SupplierDocument.supplier_id == supplier_id)
                                .order_by(SupplierDocument.name)).scalars())


def draft_request(session: Session, client_id: str, supplier_id: str, actor: str, run_id: str | None = None,
                  capability_id: str = "C16") -> OutboundAction | None:
    """Draft one request for every missing or rejected document. Queued for approval; never sent."""
    docs = [d for d in checklist(session, client_id, supplier_id, actor) if d.status in ("missing", "rejected")]
    if not docs:
        return None
    sup = session.get(Supplier, supplier_id)
    assert sup is not None
    lines = [f"Dear {sup.legal_name} team,", "",
             "To complete your supplier qualification, please send the following documents:", ""]
    lines += [f"  - {d.name}" + (" (the copy received could not be accepted)" if d.status == "rejected" else "")
              for d in docs]
    lines += ["", "PDF or image files are fine. Please include expiry dates where a document has one.", "",
              "DRAFT: not sent. Needs approval from a named external-communications approver."]
    act, _ = inbox.queue(session, client_id=client_id, kind="message", capability_id=capability_id,
                         purpose="document_request", subject=f"Documents needed to qualify {sup.legal_name}",
                         body="\n".join(lines), recipients=inbox._emails(sup), drafted_by=actor,
                         related=("supplier", sup.id), supplier_id=sup.id, run_id=run_id,
                         inputs=[provenance.ref("supplier_document", d.id, d.name) for d in docs])
    for d in docs:
        d.requested_action_id = act.id
    session.flush()
    return act


def mark_requested(session: Session, act: OutboundAction) -> None:
    """After a document request is approved, its items show as requested (still nothing was sent)."""
    for d in session.execute(select(SupplierDocument).where(SupplierDocument.requested_action_id == act.id)).scalars():
        if d.status in ("missing", "rejected"):
            d.status = "requested"


def receive(session: Session, doc: SupplierDocument, *, file_name: str, content: bytes, actor: str,
            expires_at: datetime | None = None) -> SupplierDocument:
    """Record a returned document and run automatic checks. A person still verifies it."""
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    ext = "." + file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    check("file type", ext in ALLOWED, ext or "no extension")
    check("not empty", len(content) > 0, f"{len(content)} bytes")
    check("size", len(content) <= MAX_BYTES, f"limit {MAX_BYTES // (1024 * 1024)} MB")
    if ext == ".pdf":
        check("looks like a PDF", content[:5] == b"%PDF-", "header")
    if expires_at is not None:
        check("not expired", expires_at > C.now(), f"expires {expires_at.date().isoformat()}")
    hay = file_name.lower()
    if ext in (".txt", ".md"):
        hay += " " + content[:20000].decode("utf-8", "ignore").lower()
    words = next((w for k, w in KEYWORDS.items() if k in doc.name.lower()), None)
    if words:
        check("matches document type", any(w in hay for w in words), f"expected one of {', '.join(words)}")
    before = snapshot(doc)
    doc.file_name, doc.file_sha256 = file_name, hashlib.sha256(content).hexdigest()
    doc.expires_at, doc.checks, doc.received_at = expires_at, checks, C.now()
    doc.status = "received"
    session.flush()
    provenance.record(session, entity_type="supplier_document", entity_id=doc.id,
                      derived_from=[provenance.ref("document", doc.file_sha256[:36], file_name),
                                    provenance.ref("supplier", doc.supplier_id)],
                      transform="documents.received", transform_version="1.0", details={"checks": checks})
    audit.record(session, actor=actor, action="document.received", entity_type="supplier_document",
                 entity_id=doc.id, before=before, after=snapshot(doc))
    return doc


def verify(session: Session, doc: SupplierDocument, *, accept: bool, actor: str, note: str | None) -> SupplierDocument:
    if doc.status != "received":
        raise C.ProcurementError(f"Document is {doc.status}; only a received document can be verified")
    if not accept and not (note and note.strip()):
        raise C.ProcurementError("Rejecting a document needs a note")
    failed = [c["check"] for c in doc.checks if not c["ok"]]
    if accept and failed and not (note and note.strip()):
        raise C.ProcurementError(f"Automatic checks failed ({', '.join(failed)}): accepting needs a note")
    before = snapshot(doc)
    doc.status = "verified" if accept else "rejected"
    doc.verified_by, doc.note = actor, note
    session.flush()
    audit.record(session, actor=actor, action=f"document.{doc.status}", entity_type="supplier_document",
                 entity_id=doc.id, before=before, after=snapshot(doc), note=note)
    return doc
