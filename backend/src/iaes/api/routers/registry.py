"""Commodity, supplier and source registry. Every change is audited."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from iaes.api import schemas as S
from iaes.api.deps import ActorDep, SessionDep, get_or_404
from iaes.data import audit
from iaes.data.ingestion.normalise import UNIT_CANON, UNIT_KG
from iaes.data.models import Commodity, Source, Supplier
from iaes.data.serialise import snapshot

router = APIRouter(tags=["registry"])


def _create(session, obj, actor: str, entity_type: str):  # noqa: ANN001, ANN202
    session.add(obj)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, f"{entity_type} already exists") from exc
    audit.record(session, actor=actor, action=f"{entity_type}.created", entity_type=entity_type,
                 entity_id=obj.id, after=snapshot(obj))
    return obj


def _patch(session, obj, changes: dict, actor: str, entity_type: str):  # noqa: ANN001, ANN202
    before = snapshot(obj)
    for k, v in changes.items():
        setattr(obj, k, v)
    session.flush()
    audit.record(session, actor=actor, action=f"{entity_type}.updated", entity_type=entity_type,
                 entity_id=obj.id, before=before, after=snapshot(obj))
    return obj


@router.post("/commodities", response_model=S.CommodityOut, status_code=201)
def create_commodity(body: S.CommodityIn, session: SessionDep, actor: ActorDep):
    unit = UNIT_CANON.get(body.unit.lower(), body.unit.lower())
    if unit not in UNIT_KG:
        raise HTTPException(422, f"Unknown unit '{body.unit}'")
    data = body.model_dump() | {"code": body.code.strip().upper(), "unit": unit}
    return _create(session, Commodity(**data), actor, "commodity")


@router.get("/commodities", response_model=list[S.CommodityOut])
def list_commodities(session: SessionDep):
    return session.execute(select(Commodity).order_by(Commodity.code)).scalars().all()


@router.get("/commodities/{commodity_id}", response_model=S.CommodityOut)
def get_commodity(commodity_id: str, session: SessionDep):
    return get_or_404(session, Commodity, commodity_id)


@router.patch("/commodities/{commodity_id}", response_model=S.CommodityOut)
def patch_commodity(commodity_id: str, body: S.CommodityPatch, session: SessionDep, actor: ActorDep):
    obj = get_or_404(session, Commodity, commodity_id)
    return _patch(session, obj, body.model_dump(exclude_unset=True), actor, "commodity")


@router.post("/suppliers", response_model=S.SupplierOut, status_code=201)
def create_supplier(body: S.SupplierIn, session: SessionDep, actor: ActorDep):
    data = body.model_dump()
    if data["country"]:
        data["country"] = data["country"].upper()
    data["commodity_codes"] = [c.upper() for c in data["commodity_codes"]]
    return _create(session, Supplier(**data), actor, "supplier")


@router.get("/suppliers", response_model=list[S.SupplierOut])
def list_suppliers(session: SessionDep, status: str | None = None, commodity: str | None = None):
    rows = session.execute(select(Supplier).order_by(Supplier.legal_name)).scalars().all()
    if status:
        rows = [r for r in rows if r.status == status]
    if commodity:
        rows = [r for r in rows if commodity.upper() in r.commodity_codes]
    return rows


@router.get("/suppliers/{supplier_id}", response_model=S.SupplierOut)
def get_supplier(supplier_id: str, session: SessionDep):
    return get_or_404(session, Supplier, supplier_id)


@router.patch("/suppliers/{supplier_id}", response_model=S.SupplierOut)
def patch_supplier(supplier_id: str, body: S.SupplierPatch, session: SessionDep, actor: ActorDep):
    obj = get_or_404(session, Supplier, supplier_id)
    return _patch(session, obj, body.model_dump(exclude_unset=True), actor, "supplier")


@router.post("/sources", response_model=S.SourceOut, status_code=201)
def create_source(body: S.SourceIn, session: SessionDep, actor: ActorDep):
    return _create(session, Source(**body.model_dump()), actor, "source")


@router.get("/sources", response_model=list[S.SourceOut])
def list_sources(session: SessionDep):
    return session.execute(select(Source).order_by(Source.name)).scalars().all()


@router.get("/sources/{source_id}", response_model=S.SourceOut)
def get_source(source_id: str, session: SessionDep):
    return get_or_404(session, Source, source_id)
