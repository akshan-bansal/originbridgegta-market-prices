"""Client lifecycle (SCOPE.md section 2): intake -> profile -> confirm -> map -> approve -> provision.

Every step writes the audit log; derived artifacts (deployments, provisioned
commodities) get provenance records pointing back to the profile they came from.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.ingestion.normalise import UNIT_CANON, UNIT_KG
from iaes.data.models import Client, ClientDeployment, Commodity, DemandProfile, utcnow
from iaes.data.serialise import snapshot
from iaes.mapping.mapper import map_profile
from iaes.mapping.profile import DemandProfileData, FieldProvenance, find_gaps


class LifecycleError(ValueError):
    pass


def create_client(session: Session, *, name: str, actor: str, industry: str | None = None,
                  role: str = "buyer", hq_country: str | None = None) -> Client:
    client = Client(name=name, industry=industry, role=role, hq_country=hq_country.upper() if hq_country else None)
    session.add(client)
    session.flush()
    audit.record(session, actor=actor, action="client.created", entity_type="client", entity_id=client.id,
                 after=snapshot(client))
    return client


def create_profile(session: Session, client: Client, data: DemandProfileData, *, actor: str,
                   field_provenance: dict[str, FieldProvenance] | None = None) -> DemandProfile:
    version = (session.execute(select(func.max(DemandProfile.version))
                               .where(DemandProfile.client_id == client.id)).scalar() or 0) + 1
    prov = {k: v.model_dump() for k, v in (field_provenance or {}).items()}
    profile = DemandProfile(client_id=client.id, version=version, status="draft",
                            data=data.model_dump(mode="json"), field_provenance=prov, created_by=actor)
    session.add(profile)
    # Keep the client record in step with the latest intake.
    before = snapshot(client)
    client.name = data.company.name
    client.industry = data.company.industry
    client.role = data.company.role
    client.hq_country = data.company.hq_country
    session.flush()
    audit.record(session, actor=actor, action="profile.created", entity_type="demand_profile",
                 entity_id=profile.id, after=snapshot(profile))
    if before != snapshot(client):
        audit.record(session, actor=actor, action="client.updated_from_profile", entity_type="client",
                     entity_id=client.id, before=before, after=snapshot(client))
    return profile


def profile_data(profile: DemandProfile) -> DemandProfileData:
    return DemandProfileData.model_validate(profile.data)


def gaps(profile: DemandProfile) -> list[dict[str, Any]]:
    return find_gaps(profile_data(profile), profile.field_provenance)


def confirm_field(session: Session, profile: DemandProfile, path: str, *, actor: str) -> DemandProfile:
    if profile.status != "draft":
        raise LifecycleError("Only draft profiles can be edited")
    prov = dict(profile.field_provenance)
    if path not in prov:
        raise LifecycleError(f"No extracted provenance for field '{path}'")
    before = snapshot(profile)
    prov[path] = {**prov[path], "confirmed_by": actor}
    profile.field_provenance = prov
    session.flush()
    audit.record(session, actor=actor, action="profile.field_confirmed", entity_type="demand_profile",
                 entity_id=profile.id, before=before, after=snapshot(profile), note=path)
    return profile


def confirm_fields(session: Session, profile: DemandProfile, paths: list[str], *, actor: str) -> DemandProfile:
    """Confirm several extracted fields in one step (the person has reviewed each value on screen)."""
    if profile.status != "draft":
        raise LifecycleError("Only draft profiles can be edited")
    prov = dict(profile.field_provenance)
    unknown = [p for p in paths if p not in prov]
    if unknown:
        raise LifecycleError(f"No extracted provenance for: {', '.join(unknown)}")
    todo = [p for p in paths if not prov[p].get("confirmed_by")]
    if not todo:
        return profile
    before = snapshot(profile)
    for p in todo:
        prov[p] = {**prov[p], "confirmed_by": actor}
    profile.field_provenance = prov
    session.flush()
    audit.record(session, actor=actor, action="profile.fields_confirmed", entity_type="demand_profile",
                 entity_id=profile.id, before=before, after=snapshot(profile), note=", ".join(todo))
    return profile


def confirm_profile(session: Session, profile: DemandProfile, *, actor: str) -> DemandProfile:
    if profile.status != "draft":
        raise LifecycleError(f"Profile is {profile.status}; only drafts can be confirmed")
    blocking = [g for g in gaps(profile) if g["blocking"]]
    if blocking:
        raise LifecycleError("Profile has blocking gaps: " + "; ".join(f"{g['field']}: {g['question']}"
                                                                     for g in blocking))
    for older in session.execute(select(DemandProfile).where(
            DemandProfile.client_id == profile.client_id, DemandProfile.status == "confirmed")).scalars():
        b = snapshot(older)
        older.status = "superseded"
        audit.record(session, actor=actor, action="profile.superseded", entity_type="demand_profile",
                     entity_id=older.id, before=b, after=snapshot(older))
    before = snapshot(profile)
    profile.status = "confirmed"
    profile.confirmed_by = actor
    profile.confirmed_at = utcnow()
    session.flush()
    audit.record(session, actor=actor, action="profile.confirmed", entity_type="demand_profile",
                 entity_id=profile.id, before=before, after=snapshot(profile))
    return profile


def propose_deployment(session: Session, profile: DemandProfile, *, actor: str) -> tuple[ClientDeployment, list[str]]:
    if profile.status != "confirmed":
        raise LifecycleError("Only confirmed profiles can be mapped")
    result = map_profile(profile_data(profile))
    version = (session.execute(select(func.max(ClientDeployment.version))
                               .where(ClientDeployment.client_id == profile.client_id)).scalar() or 0) + 1
    dep = ClientDeployment(
        client_id=profile.client_id, profile_id=profile.id, version=version, status="proposed",
        ruleset_version=result.ruleset_version, signals=result.signals, capabilities=result.capabilities,
        excluded=result.excluded, approval_rules=result.approval_rules, client_summary=result.client_summary,
        created_by=actor,
    )
    session.add(dep)
    session.flush()
    provenance.record(session, entity_type="client_deployment", entity_id=dep.id,
                      derived_from=[provenance.ref("demand_profile", profile.id, f"version {profile.version}")],
                      transform="mapping.rules", transform_version=result.ruleset_version,
                      details={"warnings": result.warnings, "changes": changes_from_approved(session, dep)})
    audit.record(session, actor=actor, action="deployment.proposed", entity_type="client_deployment",
                 entity_id=dep.id, after=snapshot(dep))
    return dep, result.warnings


def changes_from_approved(session: Session, dep: ClientDeployment) -> dict[str, Any] | None:
    """What this proposal changes relative to the client's current approved deployment (None if there is none).
    Approved deployments are never changed in place: a new ruleset only shows up through a new proposal."""
    cur = session.execute(select(ClientDeployment).where(
        ClientDeployment.client_id == dep.client_id, ClientDeployment.status == "approved",
        ClientDeployment.id != dep.id).order_by(ClientDeployment.version.desc())).scalars().first()
    if cur is None:
        return None
    old = {c["id"]: c for c in cur.capabilities}
    new = {c["id"]: c for c in dep.capabilities}
    key = lambda c: int(c[1:])  # noqa: E731
    return {
        "compared_with": {"deployment_id": cur.id, "version": cur.version, "ruleset_version": cur.ruleset_version},
        "ruleset_changed": cur.ruleset_version != dep.ruleset_version,
        "added": [{"id": i, "name": new[i]["name"], "reason": new[i]["reason"], "rule": new[i]["rule"]}
                  for i in sorted(new.keys() - old.keys(), key=key)],
        "removed": [{"id": i, "name": old[i]["name"]} for i in sorted(old.keys() - new.keys(), key=key)],
        "tier_changed": [{"id": i, "from": old[i]["tier"], "to": new[i]["tier"]}
                         for i in sorted(old.keys() & new.keys(), key=key) if old[i]["tier"] != new[i]["tier"]],
    }


def decide_deployment(session: Session, dep: ClientDeployment, *, decision: str, actor: str,
                      note: str | None = None) -> dict[str, Any]:
    if dep.status != "proposed":
        raise LifecycleError(f"Deployment is {dep.status}; only proposed deployments can be decided")
    if decision not in ("approve", "reject"):
        raise LifecycleError("decision must be 'approve' or 'reject'")
    if decision == "reject" and not note:
        raise LifecycleError("Rejecting a deployment requires a note")
    report: dict[str, Any] = {"provisioned": []}
    if decision == "approve":
        for older in session.execute(select(ClientDeployment).where(
                ClientDeployment.client_id == dep.client_id, ClientDeployment.status == "approved")).scalars():
            b = snapshot(older)
            older.status = "superseded"
            audit.record(session, actor=actor, action="deployment.superseded", entity_type="client_deployment",
                         entity_id=older.id, before=b, after=snapshot(older))
    before = snapshot(dep)
    dep.status = "approved" if decision == "approve" else "rejected"
    dep.decided_by = actor
    dep.decided_at = utcnow()
    dep.decision_note = note
    session.flush()
    action = {"approve": "deployment.approved", "reject": "deployment.rejected"}[decision]
    audit.record(session, actor=actor, action=action,
                 entity_type="client_deployment", entity_id=dep.id, before=before, after=snapshot(dep), note=note)
    if decision == "approve":
        report["provisioned"] = provision(session, dep, actor=actor)
    return report


def provision(session: Session, dep: ClientDeployment, *, actor: str) -> list[dict[str, Any]]:
    """Stage 4: create the records the approved deployment needs: the commodity registry (C1) and,
    when price monitoring (C12) is enabled, its monitoring rules."""
    from iaes.procurement.monitoring import provision_rules  # local import: procurement builds on mapping

    out = _provision_commodities(session, dep, actor=actor)
    out += provision_rules(session, dep, actor)
    return out


def _provision_commodities(session: Session, dep: ClientDeployment, *, actor: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not any(c["id"] == "C1" for c in dep.capabilities):
        return out
    profile = session.get(DemandProfile, dep.profile_id)
    assert profile is not None
    for line in profile_data(profile).demand_lines:
        existing = session.execute(select(Commodity).where(Commodity.code == line.commodity_code)).scalar_one_or_none()
        if existing:
            out.append({"type": "commodity", "code": line.commodity_code, "id": existing.id, "action": "exists"})
            continue
        unit = UNIT_CANON.get(line.unit.lower(), line.unit.lower())
        com = Commodity(code=line.commodity_code, name=line.commodity_name or line.commodity_code,
                        hs_code=line.hs_code, unit=unit if unit in UNIT_KG else "t",
                        attributes={"spec": line.spec} if line.spec else {})
        session.add(com)
        session.flush()
        provenance.record(session, entity_type="commodity", entity_id=com.id,
                          derived_from=[provenance.ref("demand_profile", profile.id, "demand_lines"),
                                        provenance.ref("client_deployment", dep.id)],
                          transform="provision.commodity", transform_version="1.0")
        audit.record(session, actor="system:provisioner", actor_type="system", action="commodity.provisioned",
                     entity_type="commodity", entity_id=com.id, after=snapshot(com),
                     note=f"from deployment v{dep.version}, approved by {actor}")
        out.append({"type": "commodity", "code": com.code, "id": com.id, "action": "created"})
    return out
