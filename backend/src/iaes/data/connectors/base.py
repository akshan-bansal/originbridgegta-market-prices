"""Fetching, recorded fixtures, and the connector registry."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit
from iaes.data.models import Commodity, Source
from iaes.data.serialise import snapshot

FIXTURES = Path(__file__).parent / "fixtures"
USER_AGENT = "IAES-connector/0.6 (procurement data; public statistics)"


@dataclass
class Fetched:
    method: str
    url: str
    body: Any
    content: bytes
    status: int
    fetched_at: datetime
    fixture: str | None = None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    def describe(self) -> dict[str, Any]:
        """What goes into provenance: enough to repeat the request and check the response."""
        return {"method": self.method, "url": self.url, "body": self.body, "status": self.status,
                "fetched_at": self.fetched_at.isoformat(), "bytes": len(self.content), "sha256": self.sha256,
                **({"fixture": self.fixture} if self.fixture else {})}


class Fetcher(Protocol):
    def get(self, url: str) -> Fetched: ...
    def post(self, url: str, body: Any) -> Fetched: ...


class HttpFetcher:
    """Live network. Only used outside tests."""

    def __init__(self, timeout: float = 60.0, client: httpx.Client | None = None):
        self.client = client or httpx.Client(timeout=timeout, follow_redirects=True,
                                             headers={"User-Agent": USER_AGENT})

    def get(self, url: str) -> Fetched:
        r = self.client.get(url)
        r.raise_for_status()
        return Fetched("GET", url, None, r.content, r.status_code, datetime.now(UTC))

    def post(self, url: str, body: Any) -> Fetched:
        r = self.client.post(url, json=body)
        r.raise_for_status()
        return Fetched("POST", url, body, r.content, r.status_code, datetime.now(UTC))


class FixtureFetcher:
    """Serves recorded responses: the first fixture whose key is found in the URL (and POST body) wins."""

    def __init__(self, routes: dict[str, str] | None = None, directory: Path = FIXTURES):
        self.routes = routes if routes is not None else DEFAULT_ROUTES
        self.directory = directory
        self.calls: list[tuple[str, str, Any]] = []

    def _serve(self, method: str, url: str, body: Any) -> Fetched:
        self.calls.append((method, url, body))
        probe = url + (json.dumps(body) if body is not None else "")
        for key, name in self.routes.items():
            if key in probe:
                return Fetched(method, url, body, (self.directory / name).read_bytes(), 200, datetime.now(UTC),
                               fixture=name)
        raise LookupError(f"No recorded fixture for {method} {url}")

    def get(self, url: str) -> Fetched:
        return self._serve("GET", url, None)

    def post(self, url: str, body: Any) -> Fetched:
        return self._serve("POST", url, body)


DEFAULT_ROUTES = {
    "valet/observations": "boc_valet_fx.json",
    "CMO-Historical-Data-Monthly": "worldbank_cmo_monthly.xlsx",
    '"productId": 18100258': "statcan_18100258.json",
    '"productId": 32100039': "statcan_32100039.json",
}


@dataclass(frozen=True)
class Connector:
    key: str
    title: str
    source_name: str
    url: str
    licence: str
    description: str
    cadence_days: int
    run: Callable[..., dict[str, Any]]
    loads: str  # what it produces, for the UI
    params: dict[str, str] = field(default_factory=dict)


REGISTRY: dict[str, Connector] = {}


def register(c: Connector) -> Connector:
    REGISTRY[c.key] = c
    return c


def all_connectors() -> list[Connector]:
    from iaes.data.connectors import boc, statcan, worldbank  # noqa: F401

    return list(REGISTRY.values())


def get_connector(key: str) -> Connector:
    all_connectors()
    if key not in REGISTRY:
        raise LookupError(f"Unknown connector '{key}'")
    return REGISTRY[key]


def ensure_source(session: Session, c: Connector, actor: str) -> Source:
    """The connector's Source row, with its URL and licence kept current."""
    src = session.execute(select(Source).where(Source.name == c.source_name)).scalar_one_or_none()
    if src is None:
        src = Source(name=c.source_name, kind="api", reliability_tier="A", url=c.url, licence=c.licence)
        session.add(src)
        session.flush()
        audit.record(session, actor=actor, actor_type=_actor_type(actor), action="source.created",
                     entity_type="source", entity_id=src.id, after=snapshot(src), note=f"connector {c.key}")
    elif src.licence != c.licence or src.url != c.url:
        before = snapshot(src)
        src.licence, src.url = c.licence, c.url
        session.flush()
        audit.record(session, actor=actor, actor_type=_actor_type(actor), action="source.updated",
                     entity_type="source", entity_id=src.id, before=before, after=snapshot(src))
    return src


def ensure_commodity(session: Session, code: str, name: str, unit: str, category: str, actor: str,
                     hs_code: str | None = None, attributes: dict[str, Any] | None = None) -> Commodity:
    """Registry entry for a series a connector reports (e.g. a nutrient total or a price index)."""
    com = session.execute(select(Commodity).where(Commodity.code == code)).scalar_one_or_none()
    if com is None:
        com = Commodity(code=code, name=name, unit=unit, category=category, hs_code=hs_code,
                        attributes=attributes or {})
        session.add(com)
        session.flush()
        audit.record(session, actor=actor, actor_type=_actor_type(actor), action="commodity.created",
                     entity_type="commodity", entity_id=com.id, after=snapshot(com), note="registered by a connector")
    return com


def _actor_type(actor: str) -> str:
    return "system" if actor.startswith("system:") else "user"


def month_end(year: int, month: int) -> datetime:
    nxt = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=UTC)
    return datetime.fromordinal(nxt.toordinal() - 1).replace(tzinfo=UTC)


def ingest_rows(session: Session, c: Connector, source: Source, fetched: list[Fetched], rows: list[dict[str, Any]],
                actor: str) -> dict[str, Any]:
    """Send connector rows through the normal pipeline. Rows already stored identically from this source are skipped
    (so a re-run is a no-op instead of a pile of duplicate_existing quarantines)."""
    from iaes.data.ingestion.adapters import AdapterResult
    from iaes.data.ingestion.normalise import norm_datetime
    from iaes.data.ingestion.pipeline import run_ingestion
    from iaes.data.models import Observation

    existing = {(o.commodity_code, o.region, o.metric, o.observed_at.date() if o.observed_at else None,
                 round(o.value, 6) if o.value is not None else None)
                for o in session.execute(select(Observation).where(Observation.source_id == source.id)).scalars()}
    fresh, skipped = [], 0
    for r in rows:
        when = norm_datetime(r["observed_at"])[0]
        key = (r["commodity"], r["region"], r["metric"], when.date() if when else None, round(float(r["value"]), 6))
        if key in existing:
            skipped += 1
        else:
            fresh.append(r)
    digest = hashlib.sha256("".join(f.sha256 for f in fetched).encode()).hexdigest() if len(fetched) > 1 \
        else fetched[0].sha256
    result = AdapterResult(f"connector.{c.key}", fetched[0].url[:500], digest, fresh)
    request = {"connector": c.key, "requests": [f.describe() for f in fetched], "rows_skipped_unchanged": skipped}
    run = run_ingestion(session, source=source, result=result, actor=actor, actor_type=_actor_type(actor),
                        history_ok=True, request=request)
    return {"connector": c.key, "source": source.name, "ingestion_run_id": run.id, "rows_total": run.rows_total,
            "rows_accepted": run.rows_accepted, "rows_quarantined": run.rows_quarantined,
            "rows_skipped_unchanged": skipped, "requests": request["requests"]}
