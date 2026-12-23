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
    Boolean,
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
    # Second-source cross-check result (C21): status agrees|disagrees|single_source|not_comparable, basis, band,
    # what it was compared with. Null for rows ingested before M6 or rows that failed earlier checks.
    cross_check: Mapped[dict[str, Any] | None] = mapped_column(JSON)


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


# --------------------------------------------------------------------------- phase 3: procurement intelligence


class FxRate(TimestampMixin, Base):
    """Exchange rate: 1 unit of `base` = `rate` units of `quote`, as of a date."""

    __tablename__ = "fx_rates"
    __table_args__ = (UniqueConstraint("base", "quote", "as_of"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    base: Mapped[str] = mapped_column(String(3), nullable=False)
    quote: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[float] = mapped_column(Float, nullable=False)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    source: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)


class SupplierDossier(TimestampMixin, Base):
    """A qualification dossier for one supplier, built for one client's requirements. Versioned snapshots."""

    __tablename__ = "supplier_dossiers"
    __table_args__ = (UniqueConstraint("client_id", "supplier_id", "version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    recommendation: Mapped[str] = mapped_column(String(30), nullable=False)  # ready|needs_documents|do_not_source
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)


class Rfq(TimestampMixin, Base):
    """A request for quotation drafted from the demand profile. Drafting never sends anything."""

    __tablename__ = "rfqs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    profile_id: Mapped[str] = mapped_column(ForeignKey("demand_profiles.id"), nullable=False)
    reference: Mapped[str] = mapped_column(String(40), nullable=False)
    commodity_code: Mapped[str] = mapped_column(String(40), nullable=False)
    spec: Mapped[str | None] = mapped_column(String(200))
    hs_code: Mapped[str | None] = mapped_column(String(12))
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(10), nullable=False, default="t")
    destination: Mapped[str] = mapped_column(String(120), nullable=False)
    incoterms: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    payment_terms: Mapped[str | None] = mapped_column(String(80))
    delivery_start: Mapped[datetime | None] = mapped_column(UTCDateTime)
    delivery_end: Mapped[datetime | None] = mapped_column(UTCDateTime)
    response_due: Mapped[datetime | None] = mapped_column(UTCDateTime)
    required_certifications: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    invited_supplier_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    document: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")  # draft|dispatch_pending|sent|closed
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)


class RfqQuote(TimestampMixin, Base):
    """A quote received against an RFQ, as entered by a person (with where it came from)."""

    __tablename__ = "rfq_quotes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), nullable=False, index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    unit: Mapped[str] = mapped_column(String(10), nullable=False, default="t")
    incoterm: Mapped[str] = mapped_column(String(3), nullable=False)
    origin_country: Mapped[str] = mapped_column(String(2), nullable=False)
    named_place: Mapped[str | None] = mapped_column(String(120))
    quantity: Mapped[float | None] = mapped_column(Float)
    payment_days: Mapped[int | None] = mapped_column(Integer)
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    valid_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    freight_per_t: Mapped[float | None] = mapped_column(Float)  # supplier-quoted freight, overrides the lane estimate
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(200), nullable=False)  # e.g. "email from sales@... 2026-12-03"
    entered_by: Mapped[str] = mapped_column(String(120), nullable=False)


class LandedCostScenario(TimestampMixin, Base):
    """A landed-cost table: one row per option, each with its full cost breakdown and sensitivity."""

    __tablename__ = "landed_cost_scenarios"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # rfq_comparison|custom
    rfq_id: Mapped[str | None] = mapped_column(ForeignKey("rfqs.id"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    commodity_code: Mapped[str] = mapped_column(String(40), nullable=False)
    destination: Mapped[str] = mapped_column(String(120), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    rows: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)


class MonitorRule(TimestampMixin, Base):
    """A price-monitoring rule for one client: % move over a window, or a price level crossing."""

    __tablename__ = "monitor_rules"
    __table_args__ = (UniqueConstraint("client_id", "commodity_code", "region", "kind"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    commodity_code: Mapped[str] = mapped_column(String(40), nullable=False)
    region: Mapped[str] = mapped_column(String(20), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # pct_move|above|below
    threshold: Mapped[float] = mapped_column(Float, nullable=False)  # % for pct_move, price for above/below
    currency: Mapped[str | None] = mapped_column(String(3))
    window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=28)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    origin: Mapped[str] = mapped_column(String(120), nullable=False)  # what created it, e.g. deployment:<id>
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)


class MonitorEvent(TimestampMixin, Base):
    """A monitoring rule firing on an observation. People acknowledge or dismiss it (used for alert precision)."""

    __tablename__ = "monitor_events"
    __table_args__ = (UniqueConstraint("rule_id", "observation_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    rule_id: Mapped[str] = mapped_column(ForeignKey("monitor_rules.id"), nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    observation_id: Mapped[str] = mapped_column(ForeignKey("observations.id"), nullable=False)
    baseline_observation_id: Mapped[str | None] = mapped_column(ForeignKey("observations.id"))
    value: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_value: Mapped[float | None] = mapped_column(Float)
    change_pct: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")  # open|acknowledged|dismissed
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------------------------------- phase 4: agentic operations


class OutboundAction(TimestampMixin, Base):
    """Anything that would leave the system (message, RFQ dispatch, PO, payment). Drafted, then queued for a
    named approver. This build has no delivery channel: approval never sends anything."""

    __tablename__ = "outbound_actions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # message|rfq_dispatch|purchase_order|payment
    capability_id: Mapped[str] = mapped_column(String(4), nullable=False)  # which capability drafted it
    purpose: Mapped[str] = mapped_column(String(60), nullable=False)  # e.g. rfq_reminder, document_request
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    recipients: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    related_type: Mapped[str | None] = mapped_column(String(40))
    related_id: Mapped[str | None] = mapped_column(String(36))
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("suppliers.id"))
    amount: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(3))
    approver_group: Mapped[str] = mapped_column(String(20), nullable=False)  # external_comms|transactions
    allowed_approvers: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending_approval", index=True)
    # pending_approval|approved|rejected|cancelled
    delivery_status: Mapped[str] = mapped_column(String(30), nullable=False, default="not_sent")
    drafted_by: Mapped[str] = mapped_column(String(120), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)
    surveillance_run_id: Mapped[str | None] = mapped_column(String(36), index=True)


class SupplierDocument(TimestampMixin, Base):
    """One item on a supplier's document checklist for a client: requested, received, verified or rejected."""

    __tablename__ = "supplier_documents"
    __table_args__ = (UniqueConstraint("client_id", "supplier_id", "name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="missing")
    # missing|requested|received|verified|rejected
    file_name: Mapped[str | None] = mapped_column(String(300))
    file_sha256: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    checks: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    requested_action_id: Mapped[str | None] = mapped_column(String(36))
    received_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    verified_by: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)


class Alert(TimestampMixin, Base):
    """A conditional alert or opportunity: a price signal combined with supplier/quote conditions."""

    __tablename__ = "alerts"
    __table_args__ = (UniqueConstraint("client_id", "dedupe_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # alert|opportunity
    rule: Mapped[str] = mapped_column(String(60), nullable=False)  # which condition set fired
    commodity_code: Mapped[str | None] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    conditions: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    value_estimate: Mapped[float | None] = mapped_column(Float)  # e.g. saving per year, in currency
    currency: Mapped[str | None] = mapped_column(String(3))
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")  # open|acted|dismissed
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)
    surveillance_run_id: Mapped[str | None] = mapped_column(String(36), index=True)


class SurveillanceRun(Base):
    """One scheduled (or manual) surveillance pass for a client."""

    __tablename__ = "surveillance_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    deployment_id: Mapped[str] = mapped_column(ForeignKey("client_deployments.id"), nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)  # schedule|manual
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")  # running|completed|failed
    steps: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    triggered_by: Mapped[str] = mapped_column(String(120), nullable=False)


class OutcomeBaseline(TimestampMixin, Base):
    """The client's baseline landed cost for a commodity (what they pay today), used to measure savings."""

    __tablename__ = "outcome_baselines"
    __table_args__ = (UniqueConstraint("client_id", "commodity_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    commodity_code: Mapped[str] = mapped_column(String(40), nullable=False)
    landed_cost: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    source: Mapped[str] = mapped_column(String(300), nullable=False)
    set_by: Mapped[str] = mapped_column(String(120), nullable=False)


class OutcomeSnapshot(Base):
    """A recorded outcomes report for a deployment at a point in time."""

    __tablename__ = "outcome_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    deployment_id: Mapped[str] = mapped_column(ForeignKey("client_deployments.id"), nullable=False, index=True)
    computed_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(120), nullable=False)


# --------------------------------------------------------------------------- phase 5: client data for demand and trade


class ClientSalesRecord(TimestampMixin, Base):
    """One line of client-uploaded sales (SKU-level demand). Private to the client: never used for another client."""

    __tablename__ = "client_sales"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    upload_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str] = mapped_column(String(80), nullable=False)
    commodity_code: Mapped[str] = mapped_column(String(40), nullable=False)
    region: Mapped[str] = mapped_column(String(20), nullable=False)
    period: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)  # month start
    quantity: Mapped[float] = mapped_column(Float, nullable=False)  # in the commodity's canonical unit
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    uploaded_by: Mapped[str] = mapped_column(String(120), nullable=False)


class FreightRate(TimestampMixin, Base):
    """A client-provided freight quote or rate-sheet line (C20). No live freight feed is assumed."""

    __tablename__ = "freight_rates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), nullable=False, index=True)
    upload_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    carrier: Mapped[str | None] = mapped_column(String(200))
    origin: Mapped[str] = mapped_column(String(2), nullable=False)  # ISO country
    destination: Mapped[str] = mapped_column(String(120), nullable=False)
    mode: Mapped[str] = mapped_column(String(60), nullable=False)
    freight_per_t: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    insurance_pct: Mapped[float | None] = mapped_column(Float)
    port_fees_per_t: Mapped[float | None] = mapped_column(Float)
    inland_per_t: Mapped[float | None] = mapped_column(Float)
    transit_days: Mapped[int | None] = mapped_column(Integer)
    valid_from: Mapped[datetime | None] = mapped_column(UTCDateTime)
    valid_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    uploaded_by: Mapped[str] = mapped_column(String(120), nullable=False)
