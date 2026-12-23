"""Shared helpers: capability gate, reference data, FX, freight lanes, benchmarks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import Client, ClientDeployment, DemandProfile, FxRate, Observation
from iaes.data.serialise import snapshot
from iaes.mapping.lifecycle import profile_data
from iaes.mapping.profile import DemandProfileData

REFERENCE = Path(__file__).parent / "reference"
COMPLIANCE = Path(__file__).parent.parent / "orchestrator" / "reference" / "compliance.json"


class ProcurementError(ValueError):
    """A request that cannot be served as asked (maps to HTTP 409)."""


def now() -> datetime:
    return datetime.now(UTC)


@cache
def reference(name: str) -> dict[str, Any]:
    path = COMPLIANCE if name == "compliance" else REFERENCE / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def ref_id(name: str) -> str:
    """Stable id for a reference dataset version, used in provenance."""
    return f"{name}.json@{reference(name)['as_of']}"


def ref_link(name: str, detail: str | None = None) -> dict[str, Any]:
    return provenance.ref("reference", ref_id(name), detail or reference(name)["dataset"])


# --------------------------------------------------------------------------- client context


def approved_deployment(session: Session, client_id: str) -> ClientDeployment | None:
    return session.execute(select(ClientDeployment).where(ClientDeployment.client_id == client_id,
                                                          ClientDeployment.status == "approved")
                           .order_by(ClientDeployment.version.desc())).scalars().first()


def require_capability(session: Session, client_id: str, cap_id: str) -> ClientDeployment:
    if session.get(Client, client_id) is None:
        raise LookupError(f"Client {client_id} not found")
    dep = approved_deployment(session, client_id)
    if dep is None:
        raise ProcurementError("The client has no approved deployment yet")
    if not any(c["id"] == cap_id for c in dep.capabilities):
        raise ProcurementError(f"Capability {cap_id} is not enabled in the client's approved deployment "
                               f"(v{dep.version})")
    return dep


def cap_config(dep: ClientDeployment, cap_id: str) -> dict[str, Any]:
    return next((c.get("config", {}) for c in dep.capabilities if c["id"] == cap_id), {})


def client_profile(session: Session, dep: ClientDeployment) -> tuple[DemandProfile, DemandProfileData]:
    prof = session.get(DemandProfile, dep.profile_id)
    assert prof is not None
    return prof, profile_data(prof)


def demand_line(data: DemandProfileData, commodity: str):  # noqa: ANN201
    line = next((ln for ln in data.demand_lines if ln.commodity_code == commodity), None)
    if line is None:
        raise ProcurementError(f"{commodity} is not one of the client's demand lines")
    return line


def target_currency(data: DemandProfileData) -> str:
    for ln in data.demand_lines:
        if ln.target_price:
            return ln.target_price.currency
    return data.commercial.currencies[0] if data.commercial.currencies else "CAD"


# --------------------------------------------------------------------------- compliance / tariffs


def origin_info(country: str) -> dict[str, Any]:
    return reference("compliance")["origins"].get(country.upper(), {})


def duty(country: str, hs_code: str | None) -> tuple[float, str]:
    tariffs = origin_info(country).get("tariffs", {})
    for key in ([hs_code[:6], hs_code[:4]] if hs_code else []):
        if key in tariffs:
            return float(tariffs[key]["rate_pct"]), tariffs[key]["basis"]
    if "default" in tariffs:
        return float(tariffs["default"]["rate_pct"]), tariffs["default"]["basis"]
    return 0.0, "no tariff data for this origin (assumed 0; verify)"


def sanctioned(country: str) -> bool:
    return origin_info(country).get("sanctions_status") == "restricted"


# --------------------------------------------------------------------------- freight lanes


def lane(origin: str, destination: str) -> dict[str, Any] | None:
    return next((ln for ln in reference("lanes")["lanes"]
                 if ln["origin"] == origin.upper() and ln["destination"] == destination), None)


def destination_province(destination: str) -> str | None:
    return reference("lanes")["destinations"].get(destination, {}).get("province")


# --------------------------------------------------------------------------- FX


def load_reference_fx(session: Session, actor: str) -> list[FxRate]:
    """Load the illustrative reference rates (skips pairs already present for that date)."""
    data = reference("fx")
    as_of = datetime.fromisoformat(data["as_of"]).replace(tzinfo=UTC)
    out = []
    for r in data["rates"]:
        out.append(set_fx(session, r["base"], r["quote"], r["rate"], as_of, source=data["dataset"], actor=actor,
                          derived_from=[ref_link("fx")]))
    return out


def set_fx(session: Session, base: str, quote: str, rate: float, as_of: datetime, *, source: str, actor: str,
           derived_from: list[dict[str, Any]] | None = None) -> FxRate:
    base, quote = base.upper(), quote.upper()
    if rate <= 0:
        raise ProcurementError("FX rate must be positive")
    existing = session.execute(select(FxRate).where(FxRate.base == base, FxRate.quote == quote,
                                                    FxRate.as_of == as_of)).scalar_one_or_none()
    if existing:
        return existing
    fx = FxRate(base=base, quote=quote, rate=rate, as_of=as_of, source=source, created_by=actor)
    session.add(fx)
    session.flush()
    provenance.record(session, entity_type="fx_rate", entity_id=fx.id,
                      derived_from=derived_from or [provenance.ref("source", source)],
                      transform="fx.recorded", transform_version="1.0")
    audit.record(session, actor=actor, action="fx.recorded", entity_type="fx_rate", entity_id=fx.id,
                 after=snapshot(fx))
    return fx


def fx_rate(session: Session, base: str, quote: str) -> tuple[float, FxRate | None]:
    """Latest rate to convert `base` into `quote`. Returns (rate, record); record is None for same currency."""
    base, quote = base.upper(), quote.upper()
    if base == quote:
        return 1.0, None
    direct = session.execute(select(FxRate).where(FxRate.base == base, FxRate.quote == quote)
                             .order_by(FxRate.as_of.desc())).scalars().first()
    inverse = session.execute(select(FxRate).where(FxRate.base == quote, FxRate.quote == base)
                              .order_by(FxRate.as_of.desc())).scalars().first()
    if direct and (not inverse or direct.as_of >= inverse.as_of):
        return direct.rate, direct
    if inverse:
        return 1.0 / inverse.rate, inverse
    raise ProcurementError(f"No FX rate for {base}->{quote}: record one first (PUT /fx)")


# --------------------------------------------------------------------------- market benchmark


def benchmark(session: Session, commodity: str, province: str | None) -> Observation | None:
    """Latest accepted price observation for the commodity in the province (the local market price)."""
    if not province:
        return None
    return session.execute(select(Observation).where(
        Observation.commodity_code == commodity, Observation.region == province,
        Observation.status == "accepted", Observation.metric == "price")
        .order_by(Observation.observed_at.desc())).scalars().first()


def obs_label(o: Observation) -> str:
    return f"{o.commodity_code} {o.region} {o.value:.2f} {o.currency}/{o.unit} on {o.observed_at.date().isoformat()}"
