"""Run connectors and report their state (used by the API and the `iaes-data connectors` CLI)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit
from iaes.data.connectors.base import Fetcher, FixtureFetcher, HttpFetcher, all_connectors, get_connector
from iaes.data.models import IngestionRun, Source


def make_fetcher(mode: str) -> Fetcher:
    if mode == "fixtures":
        return FixtureFetcher()
    if mode == "live":
        return HttpFetcher()
    raise ValueError("mode must be 'live' or 'fixtures'")


def run_connector(session: Session, key: str, *, actor: str, fetcher: Fetcher, **params: Any) -> dict[str, Any]:
    c = get_connector(key)
    try:
        out = c.run(session, fetcher, actor, **params)
    except LookupError:
        raise
    except Exception as e:  # noqa: BLE001 - record the failure, then surface it
        audit.record(session, actor=actor, action="connector.failed", entity_type="connector", entity_id=key,
                     note=f"{type(e).__name__}: {e}")
        raise
    out["mode"] = "fixtures" if isinstance(fetcher, FixtureFetcher) else "live"
    return out


def status(session: Session) -> list[dict[str, Any]]:
    out = []
    for c in all_connectors():
        src = session.execute(select(Source).where(Source.name == c.source_name)).scalar_one_or_none()
        last = None
        if src is not None:
            r = session.execute(select(IngestionRun).where(IngestionRun.source_id == src.id)
                                .order_by(IngestionRun.started_at.desc())).scalars().first()
            if r is not None:
                last = {"id": r.id, "started_at": r.started_at.isoformat(), "status": r.status,
                        "rows_total": r.rows_total, "rows_accepted": r.rows_accepted,
                        "rows_quarantined": r.rows_quarantined}
        out.append({"key": c.key, "title": c.title, "source": c.source_name, "source_id": src.id if src else None,
                    "url": c.url, "licence": c.licence, "description": c.description, "loads": c.loads,
                    "cadence_days": c.cadence_days, "params": c.params, "last_run": last})
    return out
