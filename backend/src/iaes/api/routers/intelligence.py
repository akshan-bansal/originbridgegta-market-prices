"""Phase 5 (M6): live connectors, second-source cross-check, demand intelligence (C19), trade & logistics (C20)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from iaes.api.deps import ActorDep, SessionDep, get_or_404
from iaes.api.routers.data import MAX_UPLOAD_BYTES
from iaes.api.routers.procurement import guard
from iaes.data.connectors import runner
from iaes.data.ingestion import crosscheck
from iaes.data.models import Client
from iaes.procurement import common as C
from iaes.procurement import demand as DEM
from iaes.procurement import trade as T

router = APIRouter(tags=["intelligence"])


class ConnectorRunIn(BaseModel):
    mode: Literal["live", "fixtures"] = "live"
    params: dict[str, Any] = Field(default_factory=dict)


@router.get("/connectors")
def list_connectors(session: SessionDep) -> list[dict[str, Any]]:
    return runner.status(session)


@router.post("/connectors/{key}/run")
def run_connector(key: str, body: ConnectorRunIn, session: SessionDep, actor: ActorDep) -> dict[str, Any]:
    try:
        return runner.run_connector(session, key, actor=actor, fetcher=runner.make_fetcher(body.mode), **body.params)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001 - network or source error
        raise HTTPException(502, f"Source request failed: {type(e).__name__}: {e}") from e


@router.get("/cross-check/coverage")
def coverage(session: SessionDep, commodity: str | None = None) -> dict[str, Any]:
    return {"config_version": crosscheck.config()["version"], "series": crosscheck.coverage(session, commodity)}


@router.get("/cross-check/config")
def cross_check_config() -> dict[str, Any]:
    return crosscheck.config()


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large")
    return data


@router.post("/clients/{client_id}/sales", status_code=201)
async def upload_sales(client_id: str, session: SessionDep, actor: ActorDep,
                       file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    get_or_404(session, Client, client_id)
    data = await _read(file)
    return guard(lambda: DEM.upload_sales(session, client_id, data, filename=file.filename or "sales.csv", actor=actor))


@router.get("/clients/{client_id}/demand-outlook")
def demand_outlook(client_id: str, session: SessionDep, commodity: str | None = Query(None)) -> dict[str, Any]:
    def go() -> dict[str, Any]:
        dep = C.require_capability(session, client_id, "C19")
        _, data = C.client_profile(session, dep)
        codes = [commodity.upper()] if commodity else [ln.commodity_code for ln in data.demand_lines]
        regions = DEM.regions_for(session, client_id)
        return {"client_id": client_id, "deployment_version": dep.version, "regions": regions,
                "outlooks": [DEM.outlook(session, c, client_id=client_id, regions=regions) for c in codes]}
    return guard(go)


@router.post("/clients/{client_id}/freight-rates", status_code=201)
async def upload_freight(client_id: str, session: SessionDep, actor: ActorDep,
                         file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    get_or_404(session, Client, client_id)
    data = await _read(file)
    return guard(lambda: T.upload_freight(session, client_id, data, filename=file.filename or "freight.csv",
                                          actor=actor))


@router.get("/clients/{client_id}/freight-rates")
def list_freight(client_id: str, session: SessionDep) -> list[dict[str, Any]]:
    get_or_404(session, Client, client_id)
    return [T.freight_dict(f) for f in T.freight_rates(session, client_id)]


@router.get("/clients/{client_id}/trade-check")
def trade_check(client_id: str, session: SessionDep) -> dict[str, Any]:
    """C20: HS checks per demand line, duty per origin, and the client's best valid freight per lane."""
    def go() -> dict[str, Any]:
        dep = C.require_capability(session, client_id, "C20")
        _, data = C.client_profile(session, dep)
        hq = data.company.hq_country
        origins = [o for o in data.geography.origins if o != hq]
        lines = []
        for ln in data.demand_lines:
            lines.append({"commodity": ln.commodity_code,
                          "hs": T.hs_check(ln.commodity_code, ln.commodity_name, ln.hs_code),
                          "duty": [{"origin": o, **{k: v for k, v in T.duty_for(o, ln.hs_code).items() if k != "ref"}}
                                   for o in origins]})
        lanes = []
        for o in origins:
            for dest in data.geography.destinations:
                fr = T.freight_for(session, client_id, o, dest)
                lanes.append({"origin": o, "destination": dest, "rate": T.freight_dict(fr) if fr else None,
                              "fallback": None if fr else "illustrative lane table"})
        return {"client_id": client_id, "tariff": {k: v for k, v in C.reference(T.TARIFF).items() if k != "items"},
                "lines": lines, "lanes": lanes}
    return guard(go)
