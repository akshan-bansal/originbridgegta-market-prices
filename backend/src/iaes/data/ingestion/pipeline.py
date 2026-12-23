"""The ingestion pipeline and quarantine review."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from iaes.config import Settings, get_settings
from iaes.data import audit, provenance
from iaes.data.ingestion import normalise as N
from iaes.data.ingestion.adapters import AdapterResult
from iaes.data.ingestion.validate import OVERRIDABLE, VALIDATOR_VERSION, Row, Validator
from iaes.data.models import IngestionRun, Observation, Source, utcnow
from iaes.data.serialise import jsonable, snapshot

TRANSFORM = "ingest.normalise_validate"
TRANSFORM_VERSION = f"n{N.NORMALISER_VERSION}-v{VALIDATOR_VERSION}"


def _normalise(raw: dict[str, Any]) -> tuple[Row, dict[str, Any]]:
    mapped, _extras = N.map_columns(raw)
    row = Row()
    code = mapped.get("commodity_code")
    row.commodity_code = None if N.blank(code) else str(code).strip().upper()
    metric = mapped.get("metric")
    row.metric = "price" if N.blank(metric) else str(metric).strip().lower()
    conversions: dict[str, Any] = {}
    for fld, fn in (("region", N.norm_region), ("unit", N.norm_unit), ("currency", N.norm_currency),
                    ("value", N.norm_number), ("observed_at", N.norm_datetime)):
        value, problem = fn(mapped.get(fld))
        setattr(row, fld, value)
        if problem:
            row.issues.append(problem)
    return row, conversions


def _convert_units(row: Row, canonical_unit: str) -> dict[str, Any]:
    """Convert row.value into the commodity's canonical unit. Returns a description for provenance."""
    if row.value is None:
        return {}
    if row.unit is None:
        if any(i.get("field") == "unit" for i in row.issues):
            return {}  # unit was given but unrecognised: row is already quarantined
        row.issues.append(N.issue("unit_assumed", f"No unit given; assumed {canonical_unit}",
                                  severity="warning", field="unit"))
        row.unit = canonical_unit
        return {"unit_assumed": canonical_unit}
    if row.unit == canonical_unit:
        return {}
    if canonical_unit not in N.UNIT_KG:
        row.issues.append(N.issue("unit_incompatible", f"Cannot convert {row.unit} to {canonical_unit}", field="unit"))
        return {}
    original = row.value
    if row.metric == "price":
        row.value = N.convert_price(original, row.unit, canonical_unit)
    else:
        row.value = N.convert_quantity(original, row.unit, canonical_unit)
    conv = {"from_value": original, "from_unit": row.unit, "to_unit": canonical_unit, "to_value": row.value}
    row.unit = canonical_unit
    return conv


def run_ingestion(
    session: Session,
    *,
    source: Source,
    result: AdapterResult,
    actor: str,
    actor_type: str = "user",
    settings: Settings | None = None,
    history_ok: bool = False,
    request: dict[str, Any] | None = None,
) -> IngestionRun:
    """Normalise, validate and store every row. `request` (connectors) describes the source request for provenance;
    `history_ok` loads old dates from an official series as history instead of quarantining them as stale."""
    settings = settings or get_settings()
    run = IngestionRun(source_id=source.id, adapter=result.adapter, input_ref=result.input_ref,
                       input_sha256=result.sha256, triggered_by=actor)
    session.add(run)
    session.flush()
    validator = Validator(session, settings, source.id, history_ok=history_ok)

    for idx, raw in enumerate(result.rows, start=1):
        row, _ = _normalise(raw)
        commodity = validator.commodity(row.commodity_code) if row.commodity_code else None
        conversion = _convert_units(row, commodity.unit) if commodity is not None and row.metric != "index" else {}
        commodity = validator.validate(row)
        status = "quarantined" if row.has_errors else "accepted"
        obs = Observation(
            commodity_id=commodity.id if commodity else None,
            commodity_code=row.commodity_code,
            region=row.region,
            metric=row.metric,
            value=row.value,
            unit=row.unit,
            currency=row.currency,
            observed_at=row.observed_at,
            source_id=source.id,
            ingestion_run_id=run.id,
            row_number=idx,
            status=status,
            issues=row.issues,
            raw=jsonable(raw),
            cross_check=row.cross_check,
        )
        session.add(obs)
        session.flush()  # make accepted rows visible to later duplicate/outlier checks in this batch
        provenance.record(
            session,
            entity_type="observation",
            entity_id=obs.id,
            derived_from=[provenance.ref("ingestion_run", run.id, f"row {idx}"),
                          provenance.ref("source", source.id)],
            transform=TRANSFORM,
            transform_version=TRANSFORM_VERSION,
            details={"raw": jsonable(raw), "conversion": conversion, "status": status,
                     "issues": [i["code"] for i in row.issues],
                     **({"cross_check": row.cross_check} if row.cross_check else {})},
        )
        run.rows_total += 1
        if status == "accepted":
            run.rows_accepted += 1
        else:
            run.rows_quarantined += 1

    run.status = "completed"
    run.finished_at = utcnow()
    provenance.record(
        session,
        entity_type="ingestion_run",
        entity_id=run.id,
        derived_from=[provenance.ref("source", source.id)],
        transform=f"adapter.{result.adapter}",
        transform_version="1.0",
        details={"input_ref": result.input_ref, "sha256": result.sha256, **({"request": request} if request else {})},
    )
    audit.record(session, actor=actor, actor_type=actor_type, action="ingestion.completed",
                 entity_type="ingestion_run", entity_id=run.id, after=snapshot(run))
    session.flush()
    return run


class ReviewError(ValueError):
    pass


def review_observation(session: Session, obs: Observation, *, decision: str, actor: str,
                       note: str | None = None) -> Observation:
    if obs.status != "quarantined":
        raise ReviewError(f"Observation is {obs.status}; only quarantined observations can be reviewed")
    if decision not in ("accept", "reject"):
        raise ReviewError("decision must be 'accept' or 'reject'")
    if decision == "accept":
        blocking = [i["code"] for i in obs.issues if i["severity"] == "error" and i["code"] not in OVERRIDABLE]
        if blocking:
            raise ReviewError(f"Cannot accept: structural issues {sorted(set(blocking))} must be fixed at source "
                              "and re-ingested; reject this row instead")
        if not note:
            raise ReviewError("Accepting a quarantined observation requires a note explaining why")
    before = snapshot(obs)
    obs.status = "accepted" if decision == "accept" else "rejected"
    obs.reviewed_by = actor
    obs.reviewed_at = utcnow()
    obs.review_note = note
    session.flush()
    audit.record(session, actor=actor, action=f"observation.review.{decision}", entity_type="observation",
                 entity_id=obs.id, before=before, after=snapshot(obs), note=note)
    return obs
