"""API request/response models."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from iaes.mapping.profile import DemandProfileData, FieldProvenance


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- clients / profiles / deployments


class ClientIn(BaseModel):
    name: str
    industry: str | None = None
    role: Literal["buyer", "seller", "trader"] = "buyer"
    hq_country: str | None = Field(None, min_length=2, max_length=2)


class ClientOut(ORM):
    id: str
    name: str
    industry: str | None
    role: str
    hq_country: str | None
    created_at: datetime


class ProfileIn(BaseModel):
    data: DemandProfileData
    field_provenance: dict[str, FieldProvenance] = {}


class ProfileOut(ORM):
    id: str
    client_id: str
    version: int
    status: str
    data: dict[str, Any]
    field_provenance: dict[str, Any]
    created_by: str
    confirmed_by: str | None
    confirmed_at: datetime | None
    created_at: datetime


class FieldConfirmIn(BaseModel):
    path: str


class DeploymentOut(ORM):
    id: str
    client_id: str
    profile_id: str
    version: int
    status: str
    ruleset_version: str
    signals: dict[str, Any]
    capabilities: list[dict[str, Any]]
    excluded: list[dict[str, Any]]
    approval_rules: dict[str, Any]
    client_summary: str
    created_by: str
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    created_at: datetime


class ProposeOut(BaseModel):
    deployment: DeploymentOut
    warnings: list[str]
    changes: dict[str, Any] | None = None  # vs the client's current approved deployment


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = None


class DecisionOut(BaseModel):
    deployment: DeploymentOut
    provisioned: list[dict[str, Any]]


class ClientDetail(ClientOut):
    profiles: list[ProfileOut]
    deployments: list[DeploymentOut]


# --- registry


class CommodityIn(BaseModel):
    code: str
    name: str
    category: str | None = None
    unit: str = "t"
    hs_code: str | None = None
    attributes: dict[str, Any] = {}


class CommodityPatch(BaseModel):
    name: str | None = None
    category: str | None = None
    hs_code: str | None = None
    attributes: dict[str, Any] | None = None


class CommodityOut(ORM):
    id: str
    code: str
    name: str
    category: str | None
    unit: str
    hs_code: str | None
    attributes: dict[str, Any]
    created_at: datetime


class SupplierIn(BaseModel):
    legal_name: str
    country: str | None = Field(None, min_length=2, max_length=2)
    province: str | None = None
    certifications: list[str] = []
    contacts: list[dict[str, Any]] = []
    commodity_codes: list[str] = []
    status: Literal["prospect", "qualified", "approved", "blocked"] = "prospect"
    risk_flags: list[str] = []


class SupplierPatch(BaseModel):
    legal_name: str | None = None
    country: str | None = None
    province: str | None = None
    certifications: list[str] | None = None
    contacts: list[dict[str, Any]] | None = None
    commodity_codes: list[str] | None = None
    status: Literal["prospect", "qualified", "approved", "blocked"] | None = None
    risk_flags: list[str] | None = None


class SupplierOut(ORM):
    id: str
    legal_name: str
    country: str | None
    province: str | None
    certifications: list[Any]
    contacts: list[Any]
    commodity_codes: list[Any]
    status: str
    risk_flags: list[Any]
    created_at: datetime


class SourceIn(BaseModel):
    name: str
    kind: Literal["file", "api", "manual", "agent"]
    reliability_tier: Literal["A", "B", "C"] = "B"
    url: str | None = None
    licence: str | None = None


class SourceOut(ORM):
    id: str
    name: str
    kind: str
    reliability_tier: str
    url: str | None
    licence: str | None
    created_at: datetime


# --- ingestion / observations


class RecordsIn(BaseModel):
    source_id: str
    records: list[dict[str, Any]] = Field(..., min_length=1)
    ref: str | None = None


class ManualIn(BaseModel):
    source_id: str
    record: dict[str, Any]


class RestIn(BaseModel):
    source_id: str
    url: str
    records_key: str | None = None


class IngestionRunOut(ORM):
    id: str
    source_id: str
    adapter: str
    input_ref: str | None
    input_sha256: str | None
    status: str
    started_at: datetime
    finished_at: datetime | None
    rows_total: int
    rows_accepted: int
    rows_quarantined: int
    error: str | None
    triggered_by: str


class ObservationOut(ORM):
    id: str
    commodity_id: str | None
    commodity_code: str | None
    region: str | None
    metric: str
    value: float | None
    unit: str | None
    currency: str | None
    observed_at: datetime | None
    source_id: str
    ingestion_run_id: str | None
    row_number: int | None
    status: str
    issues: list[dict[str, Any]]
    raw: dict[str, Any]
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_note: str | None
    cross_check: dict[str, Any] | None = None
    created_at: datetime


class ReviewIn(BaseModel):
    decision: Literal["accept", "reject"]
    note: str | None = None


class AuditOut(ORM):
    seq: int
    ts: datetime
    actor: str
    actor_type: str
    action: str
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    note: str | None
    prev_hash: str
    hash: str
