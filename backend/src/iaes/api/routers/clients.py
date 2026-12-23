"""Client intake, demand profiles and deployments."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from iaes.api import schemas as S
from iaes.api.deps import ActorDep, SessionDep, get_or_404
from iaes.data.models import Client, ClientDeployment, DemandProfile
from iaes.mapping import lifecycle as L
from iaes.mapping.capabilities import LIBRARY
from iaes.mapping.rules import RULES, RULESET_VERSION

router = APIRouter(tags=["clients"])


def _lifecycle_call(fn, *args, **kwargs):  # noqa: ANN001, ANN202
    try:
        return fn(*args, **kwargs)
    except L.LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/clients", response_model=S.ClientOut, status_code=201)
def create_client(body: S.ClientIn, session: SessionDep, actor: ActorDep):
    return L.create_client(session, actor=actor, **body.model_dump())


@router.get("/clients", response_model=list[S.ClientOut])
def list_clients(session: SessionDep):
    return session.execute(select(Client).order_by(Client.created_at.desc())).scalars().all()


@router.get("/clients/{client_id}", response_model=S.ClientDetail)
def get_client(client_id: str, session: SessionDep):
    return get_or_404(session, Client, client_id)


@router.post("/clients/{client_id}/profiles", response_model=S.ProfileOut, status_code=201)
def create_profile(client_id: str, body: S.ProfileIn, session: SessionDep, actor: ActorDep):
    client = get_or_404(session, Client, client_id)
    return L.create_profile(session, client, body.data, actor=actor, field_provenance=body.field_provenance)


@router.get("/profiles/{profile_id}", response_model=S.ProfileOut)
def get_profile(profile_id: str, session: SessionDep):
    return get_or_404(session, DemandProfile, profile_id)


@router.get("/profiles/{profile_id}/gaps")
def profile_gaps(profile_id: str, session: SessionDep):
    profile = get_or_404(session, DemandProfile, profile_id)
    gaps = L.gaps(profile)
    return {"profile_id": profile.id, "blocking": sum(1 for g in gaps if g["blocking"]), "gaps": gaps}


@router.post("/profiles/{profile_id}/fields/confirm", response_model=S.ProfileOut)
def confirm_field(profile_id: str, body: S.FieldConfirmIn, session: SessionDep, actor: ActorDep):
    profile = get_or_404(session, DemandProfile, profile_id)
    return _lifecycle_call(L.confirm_field, session, profile, body.path, actor=actor)


@router.post("/profiles/{profile_id}/fields/confirm-all", response_model=S.ProfileOut)
def confirm_all_fields(profile_id: str, session: SessionDep, actor: ActorDep):
    """Confirm every extracted field still waiting (the person has reviewed each value on screen)."""
    profile = get_or_404(session, DemandProfile, profile_id)
    paths = [p for p, v in profile.field_provenance.items() if not v.get("confirmed_by")]
    return _lifecycle_call(L.confirm_fields, session, profile, paths, actor=actor)


@router.post("/profiles/{profile_id}/confirm", response_model=S.ProfileOut)
def confirm_profile(profile_id: str, session: SessionDep, actor: ActorDep):
    profile = get_or_404(session, DemandProfile, profile_id)
    return _lifecycle_call(L.confirm_profile, session, profile, actor=actor)


@router.post("/profiles/{profile_id}/map", response_model=S.ProposeOut, status_code=201)
def map_profile(profile_id: str, session: SessionDep, actor: ActorDep):
    profile = get_or_404(session, DemandProfile, profile_id)
    dep, warnings = _lifecycle_call(L.propose_deployment, session, profile, actor=actor)
    return {"deployment": dep, "warnings": warnings, "changes": L.changes_from_approved(session, dep)}


@router.get("/clients/{client_id}/deployments", response_model=list[S.DeploymentOut])
def list_deployments(client_id: str, session: SessionDep):
    get_or_404(session, Client, client_id)
    stmt = select(ClientDeployment).where(ClientDeployment.client_id == client_id).order_by(ClientDeployment.version)
    return session.execute(stmt).scalars().all()


@router.get("/deployments/{deployment_id}", response_model=S.DeploymentOut)
def get_deployment(deployment_id: str, session: SessionDep):
    return get_or_404(session, ClientDeployment, deployment_id)


@router.post("/deployments/{deployment_id}/decision", response_model=S.DecisionOut)
def decide(deployment_id: str, body: S.DecisionIn, session: SessionDep, actor: ActorDep):
    dep = get_or_404(session, ClientDeployment, deployment_id)
    report = _lifecycle_call(L.decide_deployment, session, dep, decision=body.decision, actor=actor, note=body.note)
    return {"deployment": dep, **report}


@router.get("/capabilities", tags=["mapping"])
def capabilities():
    return [vars(c) | {"requires": list(c.requires)} for c in LIBRARY.values()]


@router.get("/rules", tags=["mapping"])
def rules():
    return {"ruleset_version": RULESET_VERSION,
            "rules": [vars(r) | {k: list(getattr(r, k)) for k in ("any_of", "all_of", "needs_enabled")}
                      for r in RULES],
            "implicit": {"C8": "added whenever any agent capability is enabled",
                         "C18": "added whenever any operate-tier capability is enabled"}}
