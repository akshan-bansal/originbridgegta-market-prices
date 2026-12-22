"""Intake agent: client document (RFP, spreadsheet export, email) -> pre-filled draft demand profile.

Every extracted field records where it came from (document + page), a quote and a
confidence. The profile is created as a draft; an account manager confirms each
extracted field before the profile can be confirmed (see mapping.profile.find_gaps).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import update
from sqlalchemy.orm import Session

from iaes.data import provenance
from iaes.data.models import AgentTask, Client, ModelCall
from iaes.mapping import lifecycle as L
from iaes.mapping.profile import DemandProfileData, FieldProvenance
from iaes.orchestrator.gateway import GatewayError
from iaes.orchestrator.mock import MockTurn, responder
from iaes.orchestrator.registry import AgentSpec, register
from iaes.orchestrator.tools import Citation, ToolContext

MAX_DOC_BYTES = 10 * 1024 * 1024

FIELD_GUIDE = """
Field paths (use exactly these; N is the 0-based demand line index):
company.name (string), company.industry (string), company.role ("buyer"|"seller"|"trader"),
company.hq_country (ISO alpha-2), company.operating_regions (list of region codes), company.size (string),
demand_lines[N].commodity_code (short upper-case code, e.g. UREA), demand_lines[N].commodity_name,
demand_lines[N].spec, demand_lines[N].hs_code, demand_lines[N].annual_volume (number),
demand_lines[N].unit (e.g. "t"), demand_lines[N].order_frequency ("spot"|"weekly"|"monthly"|"quarterly"|"annual"),
demand_lines[N].target_price ({"min": number|null, "max": number|null, "currency": "CAD", "unit": "t"}),
geography.origins (list of ISO alpha-2), geography.excluded_origins, geography.destinations (list of strings),
geography.destination_country (ISO alpha-2), geography.provinces (list of region codes),
commercial.incoterms (list), commercial.payment_terms, commercial.contract_type ("spot"|"term"|"mixed"),
commercial.currencies (list of ISO currency codes),
compliance.certifications (list), compliance.sanctions_restrictions (list), compliance.regulated_goods (bool),
current_state.existing_suppliers (list), current_state.pain_points (list),
goals (list of "reduce_cost"|"diversify_supply"|"reduce_risk"|"find_buyers"|"find_suppliers"|"monitor_market"),
authority.external_comms_approvers (list), authority.transaction_approvers (list),
authority.spend_thresholds (list of {"over": number, "currency": str, "approvers": [str]}),
preferences.max_tier ("monitor"|"advise"|"operate"), preferences.alert_threshold_pct (number)
""".strip()

SYSTEM = f"""You are the intake agent in IAES. You read a client's document (an RFP, a spreadsheet export or an
email) and extract the fields of their demand profile, so an account manager does not have to retype them.
For each field you find, return its path, its value encoded as JSON in value_json, the page it is on, a short exact
quote from the document that supports it, and your confidence from 0 to 1. Use a lower confidence (below 0.8) when the
document is vague, approximate, contradictory or you had to infer or convert the value (for example a country name to
a code). Leave out fields the document does not state; do not guess. List questions the account manager should ask the
client about missing or unclear information. Pages: text documents mark pages with <!-- page N --> comments.

{FIELD_GUIDE}

Reply only with JSON that matches the output schema."""

OUTPUT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["fields", "questions"],
    "properties": {
        "fields": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["path", "value_json", "page", "quote", "confidence"],
            "properties": {"path": {"type": "string"}, "value_json": {"type": "string"}, "page": {"type": "integer"},
                           "quote": {"type": "string"}, "confidence": {"type": "number"}}}},
        "questions": {"type": "array", "items": {"type": "string"}},
    },
}


class ExtractedField(BaseModel):
    path: str
    value_json: str
    page: int = 1
    quote: str
    confidence: float = Field(ge=0, le=1)


class IntakeOutput(BaseModel):
    fields: list[ExtractedField]
    questions: list[str]


def _build_prompt(inp: dict[str, Any], ctx: ToolContext) -> str | list[dict[str, Any]]:
    name = inp["document_name"]
    if inp.get("pdf_base64"):
        return [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": inp["pdf_base64"]}, "title": name},
                {"type": "text", "text": f"Extract the demand profile fields from the attached document '{name}'."}]
    return (f"Extract the demand profile fields from this document.\n"
            f"<document name=\"{name}\">\n{inp['text']}\n</document>")


# --------------------------------------------------------------------------- assembling the profile

_PATH = re.compile(r"([a-z_]+)(?:\[(\d+)\])?")


def _set(root: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    node: Any = root
    for i, part in enumerate(parts):
        m = _PATH.fullmatch(part)
        if not m:
            raise ValueError(f"Bad field path '{path}'")
        key, idx = m.group(1), m.group(2)
        last = i == len(parts) - 1
        if idx is None:
            if last:
                node[key] = value
            else:
                node = node.setdefault(key, {})
        else:
            lst = node.setdefault(key, [])
            j = int(idx)
            while len(lst) <= j:
                lst.append({})
            if last:
                lst[j] = value
            else:
                node = lst[j]


def assemble(fields: list[dict[str, Any]], fallback_name: str | None) -> tuple[DemandProfileData, list[dict], list[str]]:
    """Fields -> validated profile. Fields that fail validation are dropped and reported, never silently kept."""
    kept = list(fields)
    dropped: list[dict[str, Any]] = []
    questions: list[str] = []
    for _ in range(len(fields) + 1):
        data: dict[str, Any] = {}
        for f in kept:
            try:
                _set(data, f["path"], json.loads(f["value_json"]))
            except (ValueError, json.JSONDecodeError) as exc:
                dropped.append({**f, "reason": str(exc)})
        kept = [f for f in kept if f not in dropped]
        data.setdefault("company", {}).setdefault("name", fallback_name or "Unnamed client")
        data["demand_lines"] = [ln for ln in data.get("demand_lines", []) if ln]
        try:
            return DemandProfileData.model_validate(data), dropped, questions
        except ValidationError as exc:
            bad_prefixes = set()
            for err in exc.errors():
                loc = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in err["loc"]).lstrip(".")
                bad_prefixes.add(loc)
                questions.append(f"Could not use extracted value for {loc}: {err['msg']}")
            bad = [f for f in kept if any(f["path"] == b or f["path"].startswith(b + ".") or b.startswith(f["path"])
                                          for b in bad_prefixes)]
            if not bad:
                raise GatewayError(f"Extracted profile is not valid: {exc}") from exc
            dropped += [{**f, "reason": "failed validation"} for f in bad]
            kept = [f for f in kept if f not in bad]
    raise GatewayError("Could not assemble a valid profile from the extracted fields")


def create_profile_from_extraction(session: Session, task: AgentTask, ex) -> dict[str, Any]:  # noqa: ANN001
    inp = task.input
    out = ex.output
    client = session.get(Client, task.client_id) if task.client_id else None
    data, dropped, more_q = assemble(out["fields"], client.name if client else None)
    if not data.demand_lines:
        raise GatewayError("No demand lines could be extracted from the document")
    actor = f"agent:intake (task {task.id[:8]}, for {task.created_by})"
    if client is None:
        client = L.create_client(session, name=data.company.name, actor=task.created_by,
                                 role=data.company.role, industry=data.company.industry,
                                 hq_country=data.company.hq_country)
        task.client_id = client.id
        # The extraction call ran before the client existed: charge it to the new client's budget.
        session.execute(update(ModelCall).where(ModelCall.task_id == task.id, ModelCall.client_id.is_(None))
                        .values(client_id=client.id))
    used = [f for f in out["fields"] if f not in [{k: v for k, v in d.items() if k != "reason"} for d in dropped]]
    prov = {f["path"]: FieldProvenance(source=f"document:{inp['document_name']}#p{f['page']}",
                                       confidence=round(f["confidence"], 3)) for f in used}
    profile = L.create_profile(session, client, data, actor=actor, field_provenance=prov)
    doc_id = inp.get("document_sha256", "")[:36] or "unknown"
    ex.ctx.cite(Citation(f"document:{doc_id}", "document", doc_id, inp["document_name"]))
    provenance.record(session, entity_type="demand_profile", entity_id=profile.id,
                      derived_from=[provenance.ref("document", doc_id, inp["document_name"]),
                                    provenance.ref("agent_task", task.id, "intake agent")],
                      transform="intake.extract", transform_version="1.0",
                      details={"fields": len(used), "dropped": len(dropped)})
    conf = round(sum(f["confidence"] for f in used) / len(used), 3) if used else 0.0
    return {**out, "client_id": client.id, "profile_id": profile.id, "dropped": dropped,
            "questions": out["questions"] + more_q, "confidence": conf}


register(AgentSpec(
    name="intake", title="Intake agent", task_class="extraction", system_prompt=SYSTEM, output_schema=OUTPUT_SCHEMA,
    description="Reads a client document and pre-fills a draft demand profile with per-field provenance.",
    build_prompt=_build_prompt, validator=IntakeOutput, on_success=create_profile_from_extraction,
    reviewed=False,  # the human gate is per-field confirmation on the profile
    max_turns=1,
))


def document_input(name: str, data: bytes) -> dict[str, Any]:
    if len(data) > MAX_DOC_BYTES:
        raise ValueError("Document larger than 10 MB")
    sha = hashlib.sha256(data).hexdigest()
    if name.lower().endswith(".pdf") or data[:5] == b"%PDF-":
        return {"document_name": name, "document_sha256": sha, "pdf_base64": base64.b64encode(data).decode()}
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Only PDF and UTF-8 text documents (.md, .txt, .eml, .csv) are supported") from exc
    return {"document_name": name, "document_sha256": sha, "text": text}


# --------------------------------------------------------------------------- deterministic mock extractor

COUNTRIES = {"canada": "CA", "united states": "US", "usa": "US", "qatar": "QA", "morocco": "MA", "china": "CN",
             "russia": "RU", "belarus": "BY"}
GOAL_WORDS = {"reduce cost": "reduce_cost", "cut cost": "reduce_cost", "diversify": "diversify_supply",
              "reduce risk": "reduce_risk", "find buyers": "find_buyers", "find suppliers": "find_suppliers",
              "monitor": "monitor_market"}
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _num(s: str) -> float | None:
    m = _NUMBER.search(s)
    return float(m.group().replace(",", "")) if m else None


def _items(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,]", s) if x.strip()]


def mock_extract(text: str) -> dict[str, Any]:
    """A plain label parser: good enough to exercise the pipeline deterministically, not a real extractor."""
    fields: list[dict[str, Any]] = []
    page, line_idx = 1, -1

    def add(path: str, value: Any, quote: str, conf: float = 0.95) -> None:
        fields.append({"path": path, "value_json": json.dumps(value), "page": page, "quote": quote[:200],
                       "confidence": conf})

    for raw in text.splitlines():
        if m := re.search(r"<!--\s*page\s+(\d+)\s*-->", raw):
            page = int(m.group(1))
            continue
        if re.match(r"^#{2,4}\s*Line\s+\d+", raw, re.I):
            line_idx += 1
            continue
        m = re.match(r"^\s*[-*]\s*([^:]+):\s*(.+)$", raw)
        if not m:
            continue
        label, value = m.group(1).strip().lower(), m.group(2).strip()
        vague = bool(re.search(r"approx|about|around|depending|roughly|~", value, re.I))
        conf = 0.7 if vague else 0.95
        dl = f"demand_lines[{line_idx}]"
        if label == "company":
            add("company.name", value, raw)
        elif label == "industry":
            add("company.industry", value, raw)
        elif label == "role":
            add("company.role", value.lower(), raw)
        elif label == "headquarters":
            code = COUNTRIES.get(value.lower(), value.upper()[:2])
            add("company.hq_country", code, raw, 0.9)
        elif label == "company size":
            add("company.size", value, raw)
        elif label == "operating provinces":
            add("company.operating_regions", _items(value), raw)
            add("geography.provinces", _items(value), raw, 0.9)
        elif label == "commodity code" and line_idx >= 0:
            add(f"{dl}.commodity_code", value.upper(), raw)
        elif label == "product" and line_idx >= 0:
            add(f"{dl}.commodity_name", value, raw)
        elif label == "specification" and line_idx >= 0:
            add(f"{dl}.spec", value, raw)
        elif label == "hs code" and line_idx >= 0:
            add(f"{dl}.hs_code", value, raw)
        elif label == "annual volume" and line_idx >= 0:
            add(f"{dl}.annual_volume", _num(value), raw, conf)
            add(f"{dl}.unit", "t", raw, 0.9)
        elif label == "order frequency" and line_idx >= 0:
            add(f"{dl}.order_frequency", value.lower(), raw)
        elif label == "target price" and line_idx >= 0:
            cur = re.search(r"\b([A-Z]{3})\b", value)
            add(f"{dl}.target_price", {"min": None, "max": _num(value), "currency": cur.group(1) if cur else "CAD",
                                       "unit": "t"}, raw, conf)
        elif label == "origins":
            add("geography.origins", [COUNTRIES.get(x.lower(), x.upper()[:2]) for x in _items(value)], raw, 0.9)
        elif label == "delivery points":
            add("geography.destinations", _items(value), raw)
        elif label == "destination country":
            add("geography.destination_country", COUNTRIES.get(value.lower(), value.upper()[:2]), raw, 0.9)
        elif label == "incoterms":
            add("commercial.incoterms", _items(value), raw)
        elif label == "payment terms":
            add("commercial.payment_terms", value, raw)
        elif label == "contract type":
            add("commercial.contract_type", value.split()[0].lower(), raw, 0.85)
        elif label == "currencies":
            add("commercial.currencies", _items(value), raw)
        elif label == "current suppliers":
            add("current_state.existing_suppliers", [value[0].upper() + value[1:]], raw, 0.75)
        elif label == "pain points":
            add("current_state.pain_points", _items(value), raw)
        elif label == "objectives":
            goals = sorted({g for w, g in GOAL_WORDS.items() if w in value.lower()})
            add("goals", goals, raw, 0.85)
        elif label == "external communications approver":
            add("authority.external_comms_approvers", _items(value), raw)
        elif label == "transaction approver":
            add("authority.transaction_approvers", _items(value), raw)
        elif label == "spend approval":
            who = re.findall(r"[\w.+-]+@[\w.-]+", value)
            cur = re.search(r"\b([A-Z]{3})\b", value)
            add("authority.spend_thresholds", [{"over": _num(value), "currency": cur.group(1) if cur else "CAD",
                                                "approvers": who}], raw, 0.85)
        elif label == "service level":
            add("preferences.max_tier", value.split()[0].lower(), raw, 0.85)
        elif label == "alert threshold":
            add("preferences.alert_threshold_pct", _num(value), raw)
    questions = []
    if not any(f["path"] == "compliance.certifications" for f in fields):
        questions.append("Do you require any certifications from suppliers (e.g. ISO 9001, food-safety)?")
    return {"fields": fields, "questions": questions}


@responder("intake")
def _mock_intake(req) -> MockTurn:  # noqa: ANN001
    content = req.messages[0]["content"]
    if not isinstance(content, str):
        raise GatewayError("The mock provider can only read text documents; set IAES_MODEL_PROVIDER=anthropic for PDFs")
    body = content.split(">", 1)[1].rsplit("</document>", 1)[0] if "<document" in content else content
    return MockTurn(output=mock_extract(body))
