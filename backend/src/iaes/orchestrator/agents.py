"""The four analysis agents (market, supplier, quantitative, compliance) and the independent reviewer.

Each agent: a system prompt, the read-only tools it may use, a JSON output schema
(enforced with structured outputs), and a deterministic mock responder used in tests.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from iaes.orchestrator.mock import MockTurn, first_user_text, responder, tool_results
from iaes.orchestrator.registry import AgentSpec, register
from iaes.orchestrator.tools import ToolContext, latest_profile

# --------------------------------------------------------------------------- shared output schema


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STR_LIST = {"type": "array", "items": {"type": "string"}}

ANALYSIS_SCHEMA = _obj({
    "summary": {"type": "string", "description": "Two or three plain-language sentences for the account manager"},
    "findings": {"type": "array", "items": _obj({
        "statement": {"type": "string"},
        "evidence": {**_STR_LIST, "description": "Citation ids from tool results, e.g. observation:<id>"},
        "confidence": {"type": "number", "description": "0 to 1"},
    })},
    "recommendations": {"type": "array", "items": _obj({
        "action": {"type": "string"}, "rationale": {"type": "string"}, "evidence": _STR_LIST,
    })},
    "caveats": _STR_LIST,
})


class Finding(BaseModel):
    statement: str
    evidence: list[str]
    confidence: float = Field(ge=0, le=1)


class Recommendation(BaseModel):
    action: str
    rationale: str
    evidence: list[str]


class AnalysisOutput(BaseModel):
    summary: str
    findings: list[Finding]
    recommendations: list[Recommendation]
    caveats: list[str]


COMMON_RULES = """
Rules:
- Use only data returned by your tools. Every number you state must appear in a tool result.
- Every finding and recommendation lists the citation ids (such as "observation:..." or "supplier:...") of the
  records it rests on, copied exactly from the tool results. A claim without a citation is not allowed.
- When data is thin, stale (more than 14 days old), conflicting or missing, say so in caveats and lower that
  finding's confidence (0 to 1).
- You advise; a person decides. Never draft or propose sending anything to suppliers or buyers yourself.
- Reply only with JSON that matches the output schema.""".strip()


def _commodities(inp: dict[str, Any], ctx: ToolContext) -> list[str]:
    if inp.get("commodity"):
        return [str(inp["commodity"]).upper()]
    if inp.get("commodities"):
        return [str(c).upper() for c in inp["commodities"]]
    p = latest_profile(ctx.session, ctx.client_id)
    return [ln["commodity_code"] for ln in p.data["demand_lines"]] if p else []


def _prompt(task: str, inp: dict[str, Any], ctx: ToolContext) -> str:
    codes = _commodities(inp, ctx)
    lines = [task, f"Commodities: {', '.join(codes) or 'all in the demand profile'}"]
    if inp.get("question"):
        lines.append(f"Question from the account manager: {inp['question']}")
    lines.append(f"Today is {ctx.now.date().isoformat()}.")
    return "\n".join(lines)


def _codes_from(req) -> list[str]:  # noqa: ANN001
    m = re.search(r"^Commodities: (.+)$", first_user_text(req), re.M)
    return [c.strip() for c in m.group(1).split(",")] if m and "all in" not in m.group(1) else []


# --------------------------------------------------------------------------- market agent (C4)

register(AgentSpec(
    name="market", title="Market agent", capability_id="C4", task_class="analysis",
    description="Price trends, regional differences, volatility and drivers for each commodity.",
    tools=("get_demand_profile", "get_price_summary", "get_price_history"),
    output_schema=ANALYSIS_SCHEMA, validator=AnalysisOutput,
    input_schema={"commodity": "Commodity code (optional; default: every demand line)", "question": "Optional question"},
    system_prompt=f"""You are the market analyst in IAES, a procurement intelligence system for commodity buyers and sellers.
Assess recent price behaviour for the client's commodities in each region they care about: level, 4- and 12-week
moves, regional spreads, volatility and data freshness, and what that means for when and where to buy.
Start with get_demand_profile and get_price_summary; use get_price_history only for a region that needs a closer look.
{COMMON_RULES}""",
    build_prompt=lambda inp, ctx: _prompt("Analyse recent prices for this client.", inp, ctx),
))


@responder("market")
def _mock_market(req) -> MockTurn:  # noqa: ANN001
    res = tool_results(req.messages)
    codes = _codes_from(req)
    if "get_price_summary" not in res:
        return MockTurn(tool_calls=[("get_price_summary", {"commodity": c}) for c in codes])
    findings, recs, caveats, moves = [], [], [], []
    for s in res["get_price_summary"]:
        for region, r in s.get("regions", {}).items():
            latest = r["latest"]
            ev = [latest["citation"]]
            stmt = f"{s['commodity']} in {region}: latest {latest['value']} {r['currency']}/{r['unit']} on {latest['date']}"
            if r.get("change_4w"):
                ch = r["change_4w"]
                ev.append(ch["citation"])
                moves.append((ch["pct"], s["commodity"], region, ev))
                stmt += f", {ch['pct']}% over 4 weeks (from {ch['from_value']} on {ch['from_date']})"
            findings.append({"statement": stmt, "evidence": ev, "confidence": 0.85 if r["n"] >= 8 else 0.5})
            if r["days_since_latest"] > 14:
                caveats.append(f"{s['commodity']} {region} data is {r['days_since_latest']} days old.")
    if moves:
        low = min(moves)
        recs.append({"action": f"Prioritise {low[1]} purchases in {low[2]}, where the 4-week move is lowest ({low[0]}%).",
                     "rationale": "Lowest recent price momentum among monitored regions.", "evidence": low[3]})
    summary = (f"Reviewed {len(findings)} commodity-region price series. "
               + (f"4-week moves range from {min(moves)[0]}% to {max(moves)[0]}%." if moves else "No trend data."))
    return MockTurn(output={"summary": summary, "findings": findings, "recommendations": recs, "caveats": caveats})


# --------------------------------------------------------------------------- supplier agent (C5)

register(AgentSpec(
    name="supplier", title="Supplier agent", capability_id="C5", task_class="analysis",
    description="Supplier coverage per commodity: who is approved, who could be qualified, and concentration risk.",
    tools=("get_demand_profile", "list_suppliers", "get_compliance_reference"),
    output_schema=ANALYSIS_SCHEMA, validator=AnalysisOutput,
    input_schema={"commodity": "Commodity code (optional)", "question": "Optional question"},
    system_prompt=f"""You are the supplier analyst in IAES.
For each of the client's commodities, assess the supplier base: how many approved or qualified suppliers there are,
which prospects could be qualified next, concentration risk (for example dependence on one supplier), and any risk
flags or sanctioned origins that rule a supplier out. Check the client's excluded origins and sanctions restrictions.
{COMMON_RULES}""",
    build_prompt=lambda inp, ctx: _prompt("Assess the supplier base for this client.", inp, ctx),
))


@responder("supplier")
def _mock_supplier(req) -> MockTurn:  # noqa: ANN001
    res = tool_results(req.messages)
    codes = _codes_from(req)
    if "list_suppliers" not in res:
        return MockTurn(tool_calls=[("get_demand_profile", {})] + [("list_suppliers", {"commodity": c}) for c in codes])
    prof = res["get_demand_profile"][0]
    existing = prof["profile"]["current_state"]["existing_suppliers"]
    findings, recs, caveats = [], [], []
    findings.append({"statement": f"The client relies on {len(existing)} existing supplier(s).",
                     "evidence": [prof["citation"]], "confidence": 0.9})
    for lst in res["list_suppliers"]:
        sups = lst["suppliers"]
        usable = [s for s in sups if not s["risk_flags"]]
        ok = [s for s in usable if s["status"] in ("approved", "qualified")]
        prospects = [s for s in usable if s["status"] == "prospect"]
        findings.append({"statement": f"{lst['commodity']}: {len(sups)} registered supplier(s), {len(ok)} approved or "
                                      f"qualified, {len(prospects)} prospect(s) without risk flags.",
                         "evidence": [s["citation"] for s in sups], "confidence": 0.8 if sups else 0.4})
        for s in sups:
            if s["risk_flags"]:
                findings.append({"statement": f"{s['legal_name']} is flagged: {', '.join(s['risk_flags'])}; exclude it.",
                                 "evidence": [s["citation"]], "confidence": 0.9})
        for s in prospects:
            recs.append({"action": f"Start qualification of {s['legal_name']} ({s['country']}) for {lst['commodity']}.",
                         "rationale": "Adds a second qualified source and reduces single-supplier dependency.",
                         "evidence": [s["citation"], prof["citation"]]})
        if not sups:
            caveats.append(f"No suppliers registered for {lst['commodity']}.")
    summary = f"Supplier coverage reviewed for {', '.join(codes)}; {len(recs)} prospect(s) worth qualifying."
    return MockTurn(output={"summary": summary, "findings": findings, "recommendations": recs, "caveats": caveats})


# --------------------------------------------------------------------------- quantitative agent (C6)

register(AgentSpec(
    name="quant", title="Quantitative agent", capability_id="C6", task_class="analysis",
    description="Price gaps against targets, cost exposure and volatility statistics.",
    tools=("get_demand_profile", "compute_cost_exposure", "get_price_summary"),
    output_schema=ANALYSIS_SCHEMA, validator=AnalysisOutput,
    input_schema={"commodity": "Commodity code (optional)", "question": "Optional question"},
    system_prompt=f"""You are the quantitative analyst in IAES.
Quantify how current prices compare with the client's target prices, the annual cost exposure that implies at the
client's volumes, and how volatile each region is. Use compute_cost_exposure for gaps and exposure; do not do your own
arithmetic on prices when a tool has already computed the figure. State the method's limits (it ignores freight, duty
and FX) in caveats.
{COMMON_RULES}""",
    build_prompt=lambda inp, ctx: _prompt("Quantify price gaps and cost exposure for this client.", inp, ctx),
))


@responder("quant")
def _mock_quant(req) -> MockTurn:  # noqa: ANN001
    res = tool_results(req.messages)
    codes = _codes_from(req)
    if "compute_cost_exposure" not in res:
        return MockTurn(tool_calls=[("compute_cost_exposure", {"commodity": c}) for c in codes])
    findings, recs = [], []
    for ex in res["compute_cost_exposure"]:
        best = None
        for region, r in ex["regions"].items():
            if r["gap_per_unit"] is None:
                continue
            word = "above" if r["gap_per_unit"] > 0 else "below"
            findings.append({
                "statement": f"{ex['commodity']} {region}: latest {r['latest']} is {abs(r['gap_per_unit'])} {word} the "
                             f"target max {r['target_max']} ({r['gap_pct']}%).",
                "evidence": [r["latest_citation"], ex["profile_citation"]], "confidence": 0.85})
            if best is None or r["gap_per_unit"] < best[1]["gap_per_unit"]:
                best = (region, r)
        if best:
            recs.append({"action": f"Weight {ex['commodity']} buying toward {best[0]} (gap {best[1]['gap_per_unit']} per "
                                   f"{ex['unit']}).", "rationale": "Smallest gap to target among regions.",
                         "evidence": [best[1]["latest_citation"], ex["profile_citation"]]})
    return MockTurn(output={"summary": f"Target-price gaps computed for {', '.join(codes)}.", "findings": findings,
                            "recommendations": recs,
                            "caveats": ["Gaps ignore freight, duty and FX; see landed-cost scenarios."]})


# --------------------------------------------------------------------------- compliance agent (C7)

register(AgentSpec(
    name="compliance", title="Compliance agent", capability_id="C7", task_class="analysis",
    description="Sanctions, tariffs, origin rules and certification requirements for the client's flows.",
    tools=("get_demand_profile", "get_compliance_reference", "list_suppliers"),
    output_schema=ANALYSIS_SCHEMA, validator=AnalysisOutput,
    input_schema={"origin": "Origin country (optional; default: every origin in the profile)", "question": "Optional question"},
    system_prompt=f"""You are the compliance analyst in IAES.
For each origin the client buys from (and each registered supplier's country), check sanctions status, tariffs for the
relevant HS heading, preferential-origin documentation and certification requirements. The reference data is
illustrative: always add a caveat that it must be verified against official sources before acting, and recommend legal
review for anything restricted.
{COMMON_RULES}""",
    build_prompt=lambda inp, ctx: _prompt("Check compliance for this client's sourcing flows."
                                          + (f" Origin: {inp['origin']}." if inp.get("origin") else ""), inp, ctx),
))


@responder("compliance")
def _mock_compliance(req) -> MockTurn:  # noqa: ANN001
    res = tool_results(req.messages)
    if "get_demand_profile" not in res:
        return MockTurn(tool_calls=[("get_demand_profile", {}), ("list_suppliers", {"commodity": None})])
    prof = res["get_demand_profile"][0]
    p = prof["profile"]
    origins = sorted(set(p["geography"]["origins"]) | {s["country"] for s in res["list_suppliers"][0]["suppliers"]
                                                       if s["country"]})
    if "get_compliance_reference" not in res:
        hs = next((ln["hs_code"] for ln in p["demand_lines"] if ln.get("hs_code")), None)
        return MockTurn(tool_calls=[("get_compliance_reference", {"origin_country": o, "hs_code": hs}) for o in origins])
    findings, recs = [], []
    for ref in res["get_compliance_reference"]:
        if not ref.get("found"):
            findings.append({"statement": f"No reference entry for origin {ref['origin']}.", "evidence": [prof["citation"]],
                             "confidence": 0.3})
            continue
        t = ref.get("tariff") or {}
        findings.append({"statement": f"{ref['origin']}: sanctions status {ref['sanctions_status']}, tariff "
                                      f"{t.get('rate_pct')}% ({t.get('basis')}).",
                         "evidence": [ref["citation"]], "confidence": 0.6})
        if ref["sanctions_status"] != "none":
            recs.append({"action": f"Exclude origin {ref['origin']} pending legal review.",
                         "rationale": "; ".join(ref["notes"]) or "Restricted origin.", "evidence": [ref["citation"]]})
    certs = p["compliance"]["certifications"]
    findings.append({"statement": f"Required certifications in the profile: {', '.join(certs) or 'none'}.",
                     "evidence": [prof["citation"]], "confidence": 0.9})
    return MockTurn(output={"summary": f"Checked {len(origins)} origin(s) against the compliance reference.",
                            "findings": findings, "recommendations": recs,
                            "caveats": ["Reference data is illustrative; verify against official sources before acting."]})


# --------------------------------------------------------------------------- independent reviewer (C8)

REVIEW_SCHEMA = _obj({
    "verdict": {"type": "string", "enum": ["pass", "revise", "fail"]},
    "score": {"type": "number", "description": "0 to 1: share of the output that the facts support"},
    "finding_checks": {"type": "array", "items": _obj({
        "index": {"type": "integer"}, "supported": {"type": "boolean"}, "note": {"type": "string"}})},
    "issues": _STR_LIST,
})


class FindingCheck(BaseModel):
    index: int
    supported: bool
    note: str


class ReviewOutput(BaseModel):
    verdict: str
    score: float = Field(ge=0, le=1)
    finding_checks: list[FindingCheck]
    issues: list[str]


REVIEWER_PROMPT = """You are the independent reviewer in IAES. Another agent produced the output below; you did not
write it and you have not seen its reasoning. You are given the exact facts (tool results) it had access to.
Check every finding:
- Is each number in the statement present in, or directly computable from, the facts?
- Do the cited evidence ids exist in the facts and actually support the statement?
- Does the stated confidence fit the data (amount, freshness, consistency)?
Mark each finding supported or not with a short note, list any other problems (unsupported recommendations, missing
caveats, overreach), and give a score from 0 to 1 for how much of the output the facts support.
Verdict: "pass" if the output can go to a person for approval as is, "revise" if it has fixable problems, "fail" if it
is materially wrong or unsupported. Reply only with JSON that matches the schema."""


def review_prompt(agent: str, task_prompt: str, facts: list[dict[str, Any]], output: dict[str, Any]) -> str:
    return (f"Agent: {agent}\nTask given to the agent:\n{task_prompt}\n\n"
            f"<facts>\n{json.dumps(facts, default=str)}\n</facts>\n\n<output>\n{json.dumps(output)}\n</output>")


register(AgentSpec(
    name="reviewer", title="Independent reviewer", capability_id="C8", task_class="review",
    description="Checks another agent's output against the facts it used and scores it.",
    tools=(), output_schema=REVIEW_SCHEMA, validator=None, system_prompt=REVIEWER_PROMPT, reviewed=False,
    build_prompt=lambda inp, ctx: inp["prompt"],
))

_NUM = re.compile(r"-?\d+(?:\.\d+)?")


@responder("reviewer")
def _mock_reviewer(req) -> MockTurn:  # noqa: ANN001
    text = first_user_text(req)
    facts_text = text.split("<facts>", 1)[1].split("</facts>", 1)[0]
    output = json.loads(text.split("<output>", 1)[1].split("</output>", 1)[0])
    checks, issues = [], []
    for i, f in enumerate(output.get("findings", [])):
        ok_ids = bool(f["evidence"]) and all(e in facts_text for e in f["evidence"])
        missing = [n for n in _NUM.findall(f["statement"]) if n.lstrip("-") not in facts_text]
        supported = ok_ids and not missing
        note = "ok" if supported else ("unknown or missing citations" if not ok_ids else f"numbers not in facts: {missing}")
        checks.append({"index": i, "supported": supported, "note": note})
    for r in output.get("recommendations", []):
        if not r["evidence"] or not all(e in facts_text for e in r["evidence"]):
            issues.append(f"Recommendation without valid evidence: {r['action']}")
    total = len(checks) + len(output.get("recommendations", []))
    good = sum(c["supported"] for c in checks) + len(output.get("recommendations", [])) - len(issues)
    score = round(good / total, 3) if total else 0.0
    verdict = "pass" if score >= 0.8 else "revise" if score >= 0.5 else "fail"
    return MockTurn(output={"verdict": verdict, "score": score, "finding_checks": checks, "issues": issues})
