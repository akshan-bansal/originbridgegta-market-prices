"""Append-only, hash-chained audit log.

Every state change made by a user, agent or the system is written here. Each
entry's hash covers its own content and the previous entry's hash, so any
edit or deletion of history is detectable with `verify_chain`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from iaes.data.models import AuditLog, utcnow
from iaes.data.serialise import jsonable

GENESIS_HASH = "0" * 64
ACTOR_TYPES = {"user", "agent", "system"}


def _entry_hash(prev_hash: str, payload: dict[str, Any]) -> str:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev_hash + body).encode("utf-8")).hexdigest()


def _payload(entry: AuditLog) -> dict[str, Any]:
    return {
        "ts": entry.ts.isoformat(),
        "actor": entry.actor,
        "actor_type": entry.actor_type,
        "action": entry.action,
        "entity_type": entry.entity_type,
        "entity_id": entry.entity_id,
        "before": entry.before,
        "after": entry.after,
        "note": entry.note,
    }


def record(
    session: Session,
    *,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: str,
    actor_type: str = "user",
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    note: str | None = None,
) -> AuditLog:
    if actor_type not in ACTOR_TYPES:
        raise ValueError(f"actor_type must be one of {sorted(ACTOR_TYPES)}")
    if session.get_bind().dialect.name == "postgresql":
        # Serialise writers so the hash chain stays linear under concurrency.
        session.execute(text("SELECT pg_advisory_xact_lock(727274)"))
    last = session.execute(select(AuditLog.hash).order_by(AuditLog.seq.desc()).limit(1)).scalar()
    prev_hash = last or GENESIS_HASH
    ts = utcnow()
    entry = AuditLog(
        ts=ts,
        actor=actor,
        actor_type=actor_type,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=jsonable(before) if before is not None else None,
        after=jsonable(after) if after is not None else None,
        note=note,
        prev_hash=prev_hash,
        hash="",
    )
    entry.hash = _entry_hash(prev_hash, _payload(entry))
    session.add(entry)
    session.flush()
    return entry


@dataclass
class ChainReport:
    ok: bool
    entries: int
    first_bad_seq: int | None = None
    reason: str | None = None


def verify_chain(session: Session) -> ChainReport:
    prev = GENESIS_HASH
    count = 0
    for entry in session.execute(select(AuditLog).order_by(AuditLog.seq)).scalars():
        count += 1
        if entry.prev_hash != prev:
            return ChainReport(False, count, entry.seq, "prev_hash does not match previous entry")
        if _entry_hash(prev, _payload(entry)) != entry.hash:
            return ChainReport(False, count, entry.seq, "entry content does not match its hash")
        prev = entry.hash
    return ChainReport(True, count)
