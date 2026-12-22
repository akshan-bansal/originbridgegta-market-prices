"""Core data model (Phase 1).

Entities follow SCOPE.md section 5: clients, versioned demand profiles and
deployments, the commodity/supplier/source/observation schemas, ingestion
runs, provenance records and an append-only, hash-chained audit log.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class UTCDateTime(TypeDecorator):
    """Stores naive UTC, always returns timezone-aware UTC (SQLite and Postgres)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):  # noqa: ANN001
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect):  # noqa: ANN001
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


# --------------------------------------------------------------------------- clients


class Client(TimestampMixin, Base):
    __tablename__ = "clients"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    industry: Mapped[str | None] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="buyer")
    hq_country: Mapped[str | None] = mapped_column(String(2))

    profiles: Mapped[list[DemandProfile]] = relationship(
        back_populates="client", order_by="DemandProfile.version"
    )
    deployments: Mapped[list[ClientDeployment]] = relationship(
        back_populates="client", order_by="ClientDeployment.version"
    )


class DemandProfile(TimestampMixin, Base):
    """A versioned demand profile. `data` holds the structured intake (see schemas.DemandProfileData)."""

    __tablename__ = "demand_profiles"
    __table_args__ = (UniqueConstraint("client_id", "version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")  # draft|confirmed|superseded
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    # field path -> {source, confidence, confirmed_by}
    field_provenance: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    confirmed_by: Mapped[str | None] = mapped_column(String(120))
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    client: Mapped[Client] = relationship(back_populates="profiles")


class ClientDeployment(TimestampMixin, Base):
    """Mapper output: the capabilities switched on for a client, with reasons and config."""

    __tablename__ = "client_deployments"
    __table_args__ = (UniqueConstraint("client_id", "version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    profile_id: Mapped[str] = mapped_column(ForeignKey("demand_profiles.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="proposed")  # proposed|approved|rejected|superseded
    ruleset_version: Mapped[str] = mapped_column(String(40), nullable=False)
    signals: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    capabilities: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    excluded: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    approval_rules: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    client_summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)

    client: Mapped[Client] = relationship(back_populates="deployments")


# --------------------------------------------------------------------------- reference data


class Commodity(TimestampMixin, Base):
    __tablename__ = "commodities"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(80))
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="t")  # canonical unit for observations
    hs_code: Mapped[str | None] = mapped_column(String(12))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class Supplier(TimestampMixin, Base):
    __tablename__ = "suppliers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    legal_name: Mapped[str] = mapped_column(String(200), nullable=False)
    country: Mapped[str | None] = mapped_column(String(2))
    province: Mapped[str | None] = mapped_column(String(10))
    certifications: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    contacts: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    commodity_codes: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="prospect")  # prospect|qualified|approved|blocked
    risk_flags: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)


class Source(TimestampMixin, Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # file|api|manual|agent
    reliability_tier: Mapped[str] = mapped_column(String(1), nullable=False, default="B")  # A|B|C
    url: Mapped[str | None] = mapped_column(String(500))
    licence: Mapped[str | None] = mapped_column(String(500))


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    adapter: Mapped[str] = mapped_column(String(40), nullable=False)
    input_ref: Mapped[str | None] = mapped_column(String(500))  # filename / URL
    input_sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")  # running|completed|failed
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    rows_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_accepted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_quarantined: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    triggered_by: Mapped[str] = mapped_column(String(120), nullable=False)


class Observation(TimestampMixin, Base):
    """One price/volume datapoint. Rows failing validation are kept with status=quarantined."""

    __tablename__ = "observations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    commodity_id: Mapped[str | None] = mapped_column(ForeignKey("commodities.id"), index=True)
    commodity_code: Mapped[str | None] = mapped_column(String(40))
    region: Mapped[str | None] = mapped_column(String(20), index=True)
    metric: Mapped[str] = mapped_column(String(20), nullable=False, default="price")  # price|volume
    value: Mapped[float | None] = mapped_column(Float)  # normalised to commodity unit
    unit: Mapped[str | None] = mapped_column(String(20))  # canonical unit the value is per
    currency: Mapped[str | None] = mapped_column(String(3))
    observed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    ingestion_run_id: Mapped[str | None] = mapped_column(ForeignKey("ingestion_runs.id"), index=True)
    row_number: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # accepted|quarantined|rejected
    issues: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reviewed_by: Mapped[str | None] = mapped_column(String(120))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    review_note: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------------------------------- provenance & audit


class ProvenanceRecord(Base):
    """How an entity was derived: its inputs, the transform, and (Phase 2+) the model and prompt."""

    __tablename__ = "provenance_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # [{"entity_type": ..., "entity_id": ..., "detail": ...}]
    derived_from: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    transform: Mapped[str] = mapped_column(String(80), nullable=False)
    transform_version: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str | None] = mapped_column(String(80))
    prompt_hash: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class AuditLog(Base):
    """Append-only, hash-chained log. Updates and deletes are refused at the ORM layer
    (and by a database trigger on PostgreSQL, see migrations)."""

    __tablename__ = "audit_log"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)  # user|agent|system
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(Text)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)


class AppendOnlyViolation(RuntimeError):
    pass


@event.listens_for(AuditLog, "before_update")
def _refuse_audit_update(mapper, connection, target):  # noqa: ANN001
    raise AppendOnlyViolation("audit_log is append-only: updates are not allowed")


@event.listens_for(AuditLog, "before_delete")
def _refuse_audit_delete(mapper, connection, target):  # noqa: ANN001
    raise AppendOnlyViolation("audit_log is append-only: deletes are not allowed")


# --------------------------------------------------------------------------- orchestration (Phase 2)


class ClientBudget(TimestampMixin, Base):
    """Per-client monthly model budget. The gateway refuses calls once the month's spend reaches the limit."""

    __tablename__ = "client_budgets"

    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    monthly_limit_usd: Mapped[float] = mapped_column(Float, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(120), nullable=False)


class ModelCall(Base):
    """One request through the model gateway: route, model, tokens, cost, latency and outcome."""

    __tablename__ = "model_calls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id"), index=True)
    task_id: Mapped[str | None] = mapped_column(String(36), index=True)
    task_class: Mapped[str] = mapped_column(String(40), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)  # anthropic|mock
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # ok|error|refused|budget_blocked
    stop_reason: Mapped[str | None] = mapped_column(String(40))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


class AgentTask(TimestampMixin, Base):
    """A unit of agent work. State machine: queued -> running -> needs_review -> approved | rejected,
    with failed reachable from running (after retries are exhausted) and queued again on retry."""

    __tablename__ = "agent_tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id"), index=True)
    agent: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    capability_id: Mapped[str | None] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    citations: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    review: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    confidence: Mapped[float | None] = mapped_column(Float)
    confidence_breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    model: Mapped[str | None] = mapped_column(String(80))
    prompt_hash: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)


class MappingSuggestion(TimestampMixin, Base):
    """A change the LLM mapping reviewer proposes to a deployment. Never applied until a person accepts it."""

    __tablename__ = "mapping_suggestions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    deployment_id: Mapped[str] = mapped_column(ForeignKey("client_deployments.id"), nullable=False, index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("agent_tasks.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # add|remove|change_tier
    capability_id: Mapped[str] = mapped_column(String(4), nullable=False)
    tier: Mapped[str | None] = mapped_column(String(20))
    justification: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending|accepted|rejected|stale
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)
