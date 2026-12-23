"""LLM mapping reviewer (SCOPE.md §4.1 step 3).

Reads the confirmed profile and the rule-based deployment and suggests additions,
removals or tier changes, each with a justification. Suggestions are stored as
pending; nothing changes until a person accepts a suggestion, and only a
deployment that is still proposed can change.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.models import AgentTask, ClientDeployment, DemandProfile, MappingSuggestion, utcnow
from iaes.data.serialise import snapshot
from iaes.mapping.capabilities import LIBRARY
from iaes.mapping.mapper import _config
from iaes.mapping.profile import DemandProfileData
from iaes.mapping.rules import RULES, RULESET_VERSION
from iaes.orchestrator.mock import MockTurn, first_user_text, responder
from iaes.orchestrator.registry import AgentSpec, register
from iaes.orchestrator.tools import Citation, ToolContext

# Foundation and the approval inbox are not up for removal by a reviewer.
PROTECTED = {"C1", "C2", "C3", "C8", "C18"}
TIERS = ["monitor", "advise", "operate"]

SYSTEM = """You are the mapping reviewer in IAES. A deterministic rule table has mapped a client's confirmed demand
profile to a deployment: the capabilities switched on, each with a tier and a reason, and those left off with a reason.
Your job is to catch what the rules missed. Suggest a capability to add, remove, or change tier only when the profile
gives a specific reason the rules did not account for (for example a pain point, goal or constraint in free text).
Each suggestion needs a justification that quotes or names the profile fields it rests on, and a confidence from 0 to 1.
Rules you must respect:
- C1, C2, C3, C8 and C18 cannot be removed.
- Operate tier is allowed only if the client's maximum tier is operate and external-communications approvers are named.
- Do not suggest anything the deployment already has. Fewer, well-founded suggestions are better than many; an empty
  list is a valid answer.
Reply only with JSON that matches the output schema."""

OUTPUT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["overall_assessment", "suggestions"],
    "properties": {
        "overall_assessment": {"type": "string"},
        "suggestions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["action", "capability_id", "tier", "justification", "confidence"],
            "properties": {
                "action": {"type": "string", "enum": ["add", "remove", "change_tier"]},
                "capability_id": {"type": "string", "enum": list(LIBRARY)},
                "tier": {"anyOf": [{"type": "string", "enum": TIERS}, {"type": "null"}]},
                "justification": {"type": "string"},
                "confidence": {"type": "number"},
            }}},
    },
}


class Suggestion(BaseModel):
    action: str
    capability_id: str
    tier: str | None
    justification: str
    confidence: float = Field(ge=0, le=1)


class ReviewerOutput(BaseModel):
    overall_assessment: str
    suggestions: list[Suggestion]


class SuggestionError(ValueError):
    pass


def _build_prompt(inp: dict[str, Any], ctx: ToolContext) -> str:
    dep = ctx.session.get(ClientDeployment, inp["deployment_id"])
    if dep is None:
        raise ValueError("Deployment not found")
    prof = ctx.session.get(DemandProfile, dep.profile_id)
    ctx.cite(Citation(f"client_deployment:{dep.id}", "client_deployment", dep.id, f"deployment v{dep.version}"))
    ctx.cite(Citation(f"demand_profile:{prof.id}", "demand_profile", prof.id, f"profile v{prof.version}"))
    library = [{"id": c.id, "name": c.name, "phase": c.phase, "description": c.description} for c in LIBRARY.values()]
    rules = [{"id": r.id, "capability": r.capability, "reason": r.reason, "any_of": r.any_of, "all_of": r.all_of}
             for r in RULES]
    payload = {
        "profile": prof.data,
        "deployment": {"id": dep.id, "signals": dep.signals,
                       "enabled": [{k: c[k] for k in ("id", "name", "tier", "reason")} for c in dep.capabilities],
                       "excluded": dep.excluded},
        "capability_library": library, "rule_table": {"version": RULESET_VERSION, "rules": rules},
    }
    return "Review this mapping.\n<mapping>\n" + json.dumps(payload, default=str) + "\n</mapping>"


def validate(dep: ClientDeployment, prof: DemandProfileData, s: dict[str, Any]) -> str | None:
    """Return why a suggestion is invalid, or None."""
    enabled = {c["id"]: c for c in dep.capabilities}
    cap = s["capability_id"]
    if cap not in LIBRARY:
        return "unknown capability"
    if s["tier"] == "operate" and (prof.preferences.max_tier != "operate"
                                   or not prof.authority.external_comms_approvers):
        return "operate tier not allowed for this client"
    if s["action"] == "add":
        if cap in enabled:
            return "already enabled"
        if not s["tier"]:
            return "add needs a tier"
    elif s["action"] == "remove":
        if cap not in enabled:
            return "not enabled"
        if cap in PROTECTED:
            return "protected capability"
    elif s["action"] == "change_tier":
        if cap not in enabled or not s["tier"]:
            return "change_tier needs an enabled capability and a tier"
        if enabled[cap]["tier"] == s["tier"]:
            return "tier unchanged"
    return None


def store_suggestions(session: Session, task: AgentTask, ex) -> dict[str, Any]:  # noqa: ANN001
    dep = session.get(ClientDeployment, task.input["deployment_id"])
    prof = DemandProfileData.model_validate(session.get(DemandProfile, dep.profile_id).data)
    stored, discarded = [], []
    for s in ex.output["suggestions"]:
        why = validate(dep, prof, s)
        if why:
            discarded.append({**s, "reason": why})
            continue
        row = MappingSuggestion(deployment_id=dep.id, task_id=task.id, action=s["action"],
                                capability_id=s["capability_id"], tier=s["tier"], justification=s["justification"],
                                confidence=s["confidence"])
        session.add(row)
        session.flush()
        audit.record(session, actor="agent:mapping_reviewer", actor_type="agent", action="mapping_suggestion.created",
                     entity_type="mapping_suggestion", entity_id=row.id, after=snapshot(row))
        stored.append(row.id)
    confs = [s["confidence"] for s in ex.output["suggestions"]]
    return {**ex.output, "suggestion_ids": stored, "discarded": discarded,
            "confidence": round(sum(confs) / len(confs), 3) if confs else None}


register(AgentSpec(
    name="mapping_reviewer", title="Mapping reviewer", task_class="mapping_review", system_prompt=SYSTEM,
    output_schema=OUTPUT_SCHEMA, validator=ReviewerOutput, on_success=store_suggestions, reviewed=False,
    description="Suggests capability additions, removals or tier changes on top of the rule-based mapping.",
    build_prompt=_build_prompt, max_turns=1,
))


def decide(session: Session, sug: MappingSuggestion, *, decision: str, actor: str,
           note: str | None = None) -> MappingSuggestion:
    if sug.status != "pending":
        raise SuggestionError(f"Suggestion is {sug.status}")
    if decision not in ("accept", "reject"):
        raise SuggestionError("decision must be 'accept' or 'reject'")
    dep = session.get(ClientDeployment, sug.deployment_id)
    before_sug = snapshot(sug)
    if decision == "accept":
        if dep.status != "proposed":
            sug.status = "stale"
            session.flush()
            raise SuggestionError(f"Deployment is {dep.status}; suggestions can only change a proposed deployment")
        prof = DemandProfileData.model_validate(session.get(DemandProfile, dep.profile_id).data)
        why = validate(dep, prof, {"action": sug.action, "capability_id": sug.capability_id, "tier": sug.tier})
        if why:
            raise SuggestionError(f"No longer applicable: {why}")
        _apply(session, dep, sug, prof, actor)
    sug.status = "accepted" if decision == "accept" else "rejected"
    sug.decided_by, sug.decided_at, sug.decision_note = actor, utcnow(), note
    session.flush()
    audit.record(session, actor=actor, action=f"mapping_suggestion.{sug.status}", entity_type="mapping_suggestion",
                 entity_id=sug.id, before=before_sug, after=snapshot(sug), note=note)
    return sug


def _apply(session: Session, dep: ClientDeployment, sug: MappingSuggestion, prof: DemandProfileData, actor: str) -> None:
    before = snapshot(dep)
    caps = [dict(c) for c in dep.capabilities]
    excluded = [dict(x) for x in dep.excluded]
    cap = LIBRARY[sug.capability_id]
    reason = f"LLM reviewer suggestion accepted by {actor}: {sug.justification}"
    if sug.action == "add":
        caps.append({"id": cap.id, "name": cap.name, "phase": cap.phase, "tier": sug.tier, "reason": reason,
                     "rule": None, "triggered_by": {}, "config": _config(cap.id, prof),
                     "status": "built" if cap.built else "planned", "source": "llm_review"})
        excluded = [x for x in excluded if x["id"] != cap.id]
    elif sug.action == "remove":
        caps = [c for c in caps if c["id"] != cap.id]
        excluded.append({"id": cap.id, "name": cap.name, "reason": f"Removed: {reason}"})
    else:
        for c in caps:
            if c["id"] == cap.id:
                c["tier"], c["reason"] = sug.tier, f"{c['reason']} (tier changed: {reason})"
    dep.capabilities = sorted(caps, key=lambda c: int(c["id"][1:]))
    dep.excluded = sorted(excluded, key=lambda c: int(c["id"][1:]))
    session.flush()
    provenance.record(session, entity_type="client_deployment", entity_id=dep.id,
                      derived_from=[provenance.ref("mapping_suggestion", sug.id, sug.justification[:200]),
                                    provenance.ref("agent_task", sug.task_id, "mapping reviewer")],
                      transform="mapping.llm_review_accepted", transform_version="1.0",
                      details={"action": sug.action, "capability": sug.capability_id, "tier": sug.tier,
                               "accepted_by": actor})
    audit.record(session, actor=actor, action="deployment.suggestion_applied", entity_type="client_deployment",
                 entity_id=dep.id, before=before, after=snapshot(dep), note=f"{sug.action} {sug.capability_id}")


def suggestions_for(session: Session, deployment_id: str) -> list[MappingSuggestion]:
    return list(session.execute(select(MappingSuggestion).where(MappingSuggestion.deployment_id == deployment_id)
                                .order_by(MappingSuggestion.created_at)).scalars())


@responder("mapping_reviewer")
def _mock_mapping_reviewer(req) -> MockTurn:  # noqa: ANN001
    text = first_user_text(req)
    payload = json.loads(text.split("<mapping>", 1)[1].split("</mapping>", 1)[0])
    prof, dep = payload["profile"], payload["deployment"]
    enabled = {c["id"] for c in dep["enabled"]}
    pains = " ".join(prof["current_state"]["pain_points"]).lower()
    sugg = []
    if "C13" not in enabled and ("single supplier" in pains or "dependency" in pains):
        sugg.append({"action": "add", "capability_id": "C13", "tier": "advise", "confidence": 0.7,
                     "justification": "current_state.pain_points lists 'Single supplier dependency': matching the "
                                      "client to alternative suppliers addresses it, although no sourcing goal is set."})
    if "C16" not in enabled and prof["geography"]["origins"] and not prof["compliance"]["certifications"]:
        sugg.append({"action": "add", "capability_id": "C16", "tier": "monitor", "confidence": 0.4,
                     "justification": "Imports from geography.origins need certificates of origin even though "
                                      "compliance.certifications is empty."})
    if "mock-invalid" in pains:  # lets tests check that invalid suggestions are discarded
        sugg.append({"action": "remove", "capability_id": "C1", "tier": None, "confidence": 0.9,
                     "justification": "test: should be discarded as protected"})
    return MockTurn(output={"overall_assessment": f"The rule-based mapping covers the profile; {len(sugg)} "
                                                  "suggestion(s) for gaps the rules do not see.",
                            "suggestions": sugg})

