"""Per-agent eval sets (evals/<agent>.json) and their runner.

Each case gives an agent input and a list of checks on the finished task. By default
evals run on the mock provider (free, deterministic: a regression test of the
pipeline). With --live they run on Claude; that costs money and needs credentials.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from iaes.data.models import AgentTask, DemandProfile
from iaes.orchestrator import runner
from iaes.orchestrator.gateway import Gateway
from iaes.orchestrator.intake import document_input
from iaes.orchestrator.mapping_review import suggestions_for

EVAL_DIR = Path(__file__).parent / "evals"


@dataclass
class CaseResult:
    agent: str
    case: str
    passed: bool
    checks: list[dict[str, Any]] = field(default_factory=list)
    task_id: str | None = None
    status: str | None = None
    confidence: float | None = None


def load_cases(agent: str | None = None) -> dict[str, list[dict[str, Any]]]:
    out = {}
    for p in sorted(EVAL_DIR.glob("*.json")):
        if agent and p.stem != agent:
            continue
        out[p.stem] = json.loads(p.read_text(encoding="utf-8"))["cases"]
    return out


def _text(task: AgentTask) -> str:
    return json.dumps(task.output or {}, default=str)


def _check(session: Session, task: AgentTask, c: dict[str, Any]) -> tuple[bool, str]:
    kind, val = c["type"], c.get("value")
    out = task.output or {}
    if kind == "status":
        return task.status == val, f"status {task.status}"
    if kind == "min_findings":
        n = len(out.get("findings", []))
        return n >= val, f"{n} findings"
    if kind == "mentions":
        return str(val).lower() in _text(task).lower(), f"'{val}' {'found' if str(val).lower() in _text(task).lower() else 'missing'}"
    if kind == "not_mentions":
        found = str(val).lower() in json.dumps(out.get("recommendations", [])).lower()
        return not found, f"'{val}' {'in' if found else 'not in'} recommendations"
    if kind == "cites_entity_type":
        types = {c["entity_type"] for c in task.citations}
        return val in types, f"cited types {sorted(types)}"
    if kind == "all_citations_valid":
        cv = (task.confidence_breakdown or {}).get("citation_validity")
        return cv == 1.0, f"citation validity {cv}"
    if kind == "min_confidence":
        return (task.confidence or 0) >= val, f"confidence {task.confidence}"
    if kind == "verdict_in":
        v = (task.review or {}).get("verdict")
        return v in val, f"verdict {v}"
    if kind == "field_equals":
        prof = session.get(DemandProfile, out.get("profile_id", ""))
        if prof is None:
            return False, "no profile created"
        node: Any = prof.data
        for part in val["path"].replace("]", "").replace("[", ".").split("."):
            node = node[int(part)] if isinstance(node, list) else (node or {}).get(part)
        return node == val["equals"], f"{val['path']} = {node!r}"
    if kind == "field_low_confidence":
        prof = session.get(DemandProfile, out.get("profile_id", ""))
        conf = (prof.field_provenance.get(val, {}) if prof else {}).get("confidence")
        return conf is not None and conf < 0.8, f"{val} confidence {conf}"
    if kind == "suggests":
        sugs = suggestions_for(session, task.input["deployment_id"])
        hit = any(s.action == val["action"] and s.capability_id == val["capability_id"] for s in sugs)
        return hit, f"suggestions {[(s.action, s.capability_id) for s in sugs]}"
    return False, f"unknown check {kind}"


def run_case(session: Session, gw: Gateway, agent: str, case: dict[str, Any], ctx: dict[str, Any]) -> CaseResult:
    inp = dict(case.get("input", {}))
    client_id = ctx["client"].id
    if agent == "intake":
        doc = Path(ctx["samples"]) / inp.pop("document")
        inp = document_input(doc.name, doc.read_bytes())
        client_id = None
    if agent == "mapping_reviewer":
        inp = {"deployment_id": ctx["deployment"].id}
    task, _ = runner.enqueue(session, agent=agent, client_id=client_id, input=inp, actor="eval")
    runner.run_task(session, task, gw)
    checks = []
    for c in case["checks"]:
        ok, detail = _check(session, task, c)
        checks.append({**c, "passed": ok, "detail": detail})
    return CaseResult(agent, case["name"], all(c["passed"] for c in checks), checks, task.id, task.status,
                      task.confidence)


def run_evals(session: Session, gw: Gateway, ctx: dict[str, Any], agent: str | None = None) -> dict[str, Any]:
    results = [run_case(session, gw, a, case, ctx) for a, cases in load_cases(agent).items() for case in cases]
    by_agent: dict[str, dict[str, Any]] = {}
    for r in results:
        a = by_agent.setdefault(r.agent, {"cases": 0, "passed": 0})
        a["cases"] += 1
        a["passed"] += int(r.passed)
    for a in by_agent.values():
        a["pass_rate"] = round(a["passed"] / a["cases"], 3)
    return {"provider": gw.provider.name, "agents": by_agent,
            "results": [vars(r) for r in results]}
