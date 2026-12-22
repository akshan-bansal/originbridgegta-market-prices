"""Ingestion, observations, quarantine review, provenance and audit."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select

from iaes.api import schemas as S
from iaes.api.deps import ActorDep, SessionDep, get_or_404
from iaes.data import audit, provenance
from iaes.data.ingestion import adapters
from iaes.data.ingestion.pipeline import ReviewError, review_observation, run_ingestion
from iaes.data.models import AuditLog, IngestionRun, Observation, Source

router = APIRouter(tags=["data"])

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@router.post("/ingest/file", response_model=S.IngestionRunOut, status_code=201)
async def ingest_file(session: SessionDep, actor: ActorDep, source_id: Annotated[str, Form()],
                      file: Annotated[UploadFile, File()]):
    source = get_or_404(session, Source, source_id)
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File larger than 20 MB")
    try:
        result = adapters.from_file(data, file.filename or "upload.csv")
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(422, f"Could not read file: {exc}") from exc
    return run_ingestion(session, source=source, result=result, actor=actor)


@router.post("/ingest/records", response_model=S.IngestionRunOut, status_code=201)
def ingest_records(body: S.RecordsIn, session: SessionDep, actor: ActorDep):
    source = get_or_404(session, Source, body.source_id)
    return run_ingestion(session, source=source, result=adapters.from_records(body.records, body.ref), actor=actor)


@router.post("/ingest/manual", response_model=S.IngestionRunOut, status_code=201)
def ingest_manual(body: S.ManualIn, session: SessionDep, actor: ActorDep):
    source = get_or_404(session, Source, body.source_id)
    result = adapters.from_records([body.record], ref="manual entry", adapter="manual")
    return run_ingestion(session, source=source, result=result, actor=actor)


@router.post("/ingest/rest", response_model=S.IngestionRunOut, status_code=201)
def ingest_rest(body: S.RestIn, session: SessionDep, actor: ActorDep):
    source = get_or_404(session, Source, body.source_id)
    try:
        result = adapters.from_rest(body.url, body.records_key)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, f"Could not fetch records: {exc}") from exc
    return run_ingestion(session, source=source, result=result, actor=actor)


@router.get("/ingestion-runs", response_model=list[S.IngestionRunOut])
def list_runs(session: SessionDep, limit: int = Query(50, le=500)):
    return session.execute(select(IngestionRun).order_by(IngestionRun.started_at.desc()).limit(limit)).scalars().all()


@router.get("/ingestion-runs/{run_id}", response_model=S.IngestionRunOut)
def get_run(run_id: str, session: SessionDep):
    return get_or_404(session, IngestionRun, run_id)


@router.get("/observations", response_model=list[S.ObservationOut])
def list_observations(
    session: SessionDep,
    commodity: str | None = None,
    region: str | None = None,
    status: str | None = "accepted",
    start: datetime | None = Query(None, alias="from"),
    end: datetime | None = Query(None, alias="to"),
    run_id: str | None = None,
    limit: int = Query(500, le=5000),
):
    stmt = select(Observation)
    if commodity:
        stmt = stmt.where(Observation.commodity_code == commodity.upper())
    if region:
        stmt = stmt.where(Observation.region == region.upper())
    if status and status != "all":
        stmt = stmt.where(Observation.status == status)
    if start:
        stmt = stmt.where(Observation.observed_at >= start)
    if end:
        stmt = stmt.where(Observation.observed_at <= end)
    if run_id:
        stmt = stmt.where(Observation.ingestion_run_id == run_id)
    stmt = stmt.order_by(Observation.observed_at.desc().nullslast(), Observation.row_number).limit(limit)
    return session.execute(stmt).scalars().all()


@router.get("/quarantine", response_model=list[S.ObservationOut])
def quarantine(session: SessionDep, limit: int = Query(500, le=5000)):
    stmt = select(Observation).where(Observation.status == "quarantined").order_by(Observation.created_at).limit(limit)
    return session.execute(stmt).scalars().all()


@router.get("/observations/{observation_id}", response_model=S.ObservationOut)
def get_observation(observation_id: str, session: SessionDep):
    return get_or_404(session, Observation, observation_id)


@router.post("/observations/{observation_id}/review", response_model=S.ObservationOut)
def review(observation_id: str, body: S.ReviewIn, session: SessionDep, actor: ActorDep):
    obs = get_or_404(session, Observation, observation_id)
    try:
        return review_observation(session, obs, decision=body.decision, actor=actor, note=body.note)
    except ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/provenance/{entity_type}/{entity_id}", tags=["provenance"])
def get_provenance(entity_type: str, entity_id: str, session: SessionDep, depth: int = Query(10, le=25)):
    tree = provenance.trace(session, entity_type, entity_id, max_depth=depth)
    if not tree["derivations"]:
        raise HTTPException(404, f"No provenance recorded for {entity_type} {entity_id}")
    return tree


@router.get("/audit", response_model=list[S.AuditOut], tags=["audit"])
def list_audit(session: SessionDep, entity_type: str | None = None, entity_id: str | None = None,
               action: str | None = None, limit: int = Query(200, le=2000)):
    stmt = select(AuditLog)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return session.execute(stmt.order_by(AuditLog.seq.desc()).limit(limit)).scalars().all()


@router.get("/audit/verify", tags=["audit"])
def verify_audit(session: SessionDep):
    return vars(audit.verify_chain(session))
