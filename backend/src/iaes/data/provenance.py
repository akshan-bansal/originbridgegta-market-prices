"""Provenance: record and trace how every derived value was produced."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data.models import ProvenanceRecord
from iaes.data.serialise import jsonable


def ref(entity_type: str, entity_id: str, detail: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"entity_type": entity_type, "entity_id": entity_id}
    if detail:
        out["detail"] = detail
    return out


def record(
    session: Session,
    *,
    entity_type: str,
    entity_id: str,
    derived_from: list[dict[str, Any]],
    transform: str,
    transform_version: str,
    details: dict[str, Any] | None = None,
    model: str | None = None,
    prompt_hash: str | None = None,
) -> ProvenanceRecord:
    rec = ProvenanceRecord(
        entity_type=entity_type,
        entity_id=entity_id,
        derived_from=derived_from,
        transform=transform,
        transform_version=transform_version,
        details=jsonable(details or {}),
        model=model,
        prompt_hash=prompt_hash,
    )
    session.add(rec)
    session.flush()
    return rec


def records_for(session: Session, entity_type: str, entity_id: str) -> list[ProvenanceRecord]:
    stmt = (
        select(ProvenanceRecord)
        .where(ProvenanceRecord.entity_type == entity_type, ProvenanceRecord.entity_id == entity_id)
        .order_by(ProvenanceRecord.created_at)
    )
    return list(session.execute(stmt).scalars())


def trace(session: Session, entity_type: str, entity_id: str, max_depth: int = 10) -> dict[str, Any]:
    """Return the provenance tree for an entity, following `derived_from` links."""

    def walk(etype: str, eid: str, depth: int, seen: frozenset[tuple[str, str]]) -> dict[str, Any]:
        node: dict[str, Any] = {"entity_type": etype, "entity_id": eid, "derivations": []}
        if depth >= max_depth or (etype, eid) in seen:
            node["truncated"] = True
            return node
        for rec in records_for(session, etype, eid):
            node["derivations"].append(
                {
                    "transform": rec.transform,
                    "transform_version": rec.transform_version,
                    "model": rec.model,
                    "prompt_hash": rec.prompt_hash,
                    "details": rec.details,
                    "created_at": rec.created_at.isoformat(),
                    "inputs": [
                        {**walk(i["entity_type"], i["entity_id"], depth + 1, seen | {(etype, eid)}),
                         **({"detail": i["detail"]} if "detail" in i else {})}
                        for i in rec.derived_from
                    ],
                }
            )
        return node

    return walk(entity_type, entity_id, 0, frozenset())
