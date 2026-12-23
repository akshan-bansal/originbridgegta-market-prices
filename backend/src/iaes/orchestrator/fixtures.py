"""Load the fictional sample client (SCOPE.md §4.4) and its data, for evals, tests and demos."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit
from iaes.data.ingestion import adapters
from iaes.data.ingestion.pipeline import run_ingestion
from iaes.data.models import Source, Supplier
from iaes.data.serialise import snapshot
from iaes.mapping import lifecycle as L
from iaes.mapping.profile import DemandProfileData

SAMPLES = Path(__file__).resolve().parents[4] / "samples"


def load_suppliers(session: Session, actor: str, path: Path | None = None) -> list[Supplier]:
    data = json.loads((path or SAMPLES / "sample_suppliers.json").read_text(encoding="utf-8"))
    out = []
    for s in data["suppliers"]:
        existing = session.execute(select(Supplier).where(Supplier.legal_name == s["legal_name"])).scalar_one_or_none()
        if existing:
            out.append(existing)
            continue
        sup = Supplier(**s)
        session.add(sup)
        session.flush()
        audit.record(session, actor=actor, action="supplier.created", entity_type="supplier", entity_id=sup.id,
                     after=snapshot(sup))
        out.append(sup)
    return out


def load_sample(session: Session, actor: str = "fixture") -> dict[str, Any]:
    """Sample client confirmed + mapped + approved, sample prices ingested, sample suppliers registered."""
    payload = json.loads((SAMPLES / "sample_client_profile.json").read_text(encoding="utf-8"))
    data = DemandProfileData.model_validate(payload["data"])
    client = L.create_client(session, name=data.company.name, actor=actor)
    profile = L.create_profile(session, client, data, actor=actor)
    L.confirm_profile(session, profile, actor=actor)
    dep, _ = L.propose_deployment(session, profile, actor=actor)
    L.decide_deployment(session, dep, decision="approve", actor=actor, note="fixture")
    src = Source(name="Sample price file", kind="file", reliability_tier="B")
    session.add(src)
    session.flush()
    csv = SAMPLES / "prices_sample.csv"
    run = run_ingestion(session, source=src, result=adapters.from_file(csv.read_bytes(), csv.name), actor=actor)
    suppliers = load_suppliers(session, actor)
    session.flush()
    return {"client": client, "profile": profile, "deployment": dep, "source": src, "run": run, "suppliers": suppliers}
