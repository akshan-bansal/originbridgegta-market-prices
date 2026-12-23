"""Phase 3 demo data for the sample client: FX, an urea RFQ with quotes, its comparison, dossiers, monitoring."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data.models import FxRate, Supplier
from iaes.procurement import common as C
from iaes.procurement import dossier, monitoring, rfq

SAMPLES = Path(__file__).resolve().parents[4] / "samples"


def load_demo(session: Session, client_id: str, actor: str = "fixture") -> dict[str, Any]:
    if session.execute(select(FxRate)).first() is None:
        C.load_reference_fx(session, actor)
    spec = json.loads((SAMPLES / "sample_quotes.json").read_text(encoding="utf-8"))
    r = rfq.create(session, client_id, commodity=spec["rfq"]["commodity"], destination=spec["rfq"]["destination"],
                   actor=actor)
    by_name = {s.legal_name: s for s in session.execute(select(Supplier)).scalars()}
    for q in spec["quotes"]:
        fields = {k: v for k, v in q.items() if k not in ("supplier", "valid_days")}
        rfq.add_quote(session, r, actor=actor, supplier_id=by_name[q["supplier"]].id,
                      valid_until=C.now() + timedelta(days=q["valid_days"]), **fields)
    comparison = rfq.compare(session, r, actor)
    dossiers = []
    dep = C.approved_deployment(session, client_id)
    _, data = C.client_profile(session, dep)
    codes = {ln.commodity_code for ln in data.demand_lines}
    for s in by_name.values():
        if codes & set(s.commodity_codes or []):
            dossiers.append(dossier.build(session, client_id, s.id, actor))
    monitoring.provision_rules(session, dep, actor)  # no-op if approval already provisioned them
    events = monitoring.evaluate(session, client_id)
    return {"rfq": r, "comparison": comparison, "dossiers": dossiers, "events": events}
