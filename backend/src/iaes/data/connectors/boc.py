"""Bank of Canada Valet API: daily FX (USD/CAD, EUR/CAD) into `fx_rates`."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.connectors.base import Connector, Fetcher, _actor_type, ensure_source, register
from iaes.data.models import FxRate, IngestionRun, utcnow
from iaes.data.serialise import snapshot

BASE = "https://www.bankofcanada.ca/valet/observations/{series}/json?start_date={start}&end_date={end}"
SERIES = {"FXUSDCAD": ("USD", "CAD"), "FXEURCAD": ("EUR", "CAD")}
LICENCE = ("Bank of Canada terms of use (https://www.bankofcanada.ca/terms/): reproduction allowed with attribution "
           "to the Bank of Canada as the source, stating any changes. Rates are indicative, for statistical and "
           "analytical purposes only, not a benchmark for executing FX trades; underlying data from LSEG. "
           "Notify the Bank if used in a paid service.")


def fx_exists(session: Session, base: str, quote: str, when: datetime) -> bool:
    from sqlalchemy import select

    return session.execute(select(FxRate.id).where(FxRate.base == base, FxRate.quote == quote,
                                                   FxRate.as_of == when)).first() is not None


def run(session: Session, fetcher: Fetcher, actor: str, *, start: str | None = None, end: str | None = None,
        **_: Any) -> dict[str, Any]:
    from iaes.procurement.common import set_fx

    c = CONNECTOR
    src = ensure_source(session, c, actor)
    end = end or datetime.now(UTC).date().isoformat()
    start = start or (datetime.fromisoformat(end) - timedelta(days=60)).date().isoformat()
    f = fetcher.get(BASE.format(series=",".join(SERIES), start=start, end=end))
    data = json.loads(f.content)
    run_ = IngestionRun(source_id=src.id, adapter="connector.boc_fx", input_ref=f.url[:500], input_sha256=f.sha256,
                        triggered_by=actor)
    session.add(run_)
    session.flush()
    created = skipped = 0
    for ob in data.get("observations", []):
        when = datetime.fromisoformat(ob["d"]).replace(tzinfo=UTC)
        for sid, (base, quote) in SERIES.items():
            v = (ob.get(sid) or {}).get("v")
            if v in (None, ""):
                continue
            run_.rows_total += 1
            if fx_exists(session, base, quote, when):
                skipped += 1
                continue
            set_fx(session, base, quote, float(v), when, source=src.name, actor=actor,
                   derived_from=[provenance.ref("ingestion_run", run_.id, f"Valet {sid} {ob['d']}")])
            created += 1
    run_.rows_accepted = created
    run_.status, run_.finished_at = "completed", utcnow()
    provenance.record(session, entity_type="ingestion_run", entity_id=run_.id,
                      derived_from=[provenance.ref("source", src.id)], transform="adapter.connector.boc_fx",
                      transform_version="1.0", details={"input_ref": f.url, "sha256": f.sha256,
                                                        "request": {"connector": c.key, "requests": [f.describe()]}})
    audit.record(session, actor=actor, actor_type=_actor_type(actor), action="ingestion.completed",
                 entity_type="ingestion_run", entity_id=run_.id, after=snapshot(run_))
    return {"connector": c.key, "source": src.name, "ingestion_run_id": run_.id, "rows_total": run_.rows_total,
            "rows_accepted": run_.rows_accepted, "rows_quarantined": 0, "rows_skipped_unchanged": skipped,
            "requests": [f.describe()]}


CONNECTOR = register(Connector(
    key="boc_fx", title="Bank of Canada FX (Valet)", source_name="Bank of Canada Valet", url="https://www.bankofcanada.ca/valet/docs",
    licence=LICENCE, cadence_days=1, run=run, loads="fx_rates: USD/CAD and EUR/CAD daily averages",
    description="Daily average exchange rates from the Bank of Canada's Valet API.",
    params={"start": "ISO date (default: 60 days before end)", "end": "ISO date (default: today)"}))
