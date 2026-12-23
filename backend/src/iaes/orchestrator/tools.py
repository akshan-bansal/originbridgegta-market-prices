"""Tools agents can call. All are read-only views of our own data: agents have no way to change
records, send messages or transact. Numbers are computed here in code, not by the model, and every
result carries citation ids ("observation:<id>", "supplier:<id>", ...) the agent must quote.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data.models import DemandProfile, Observation, Source, Supplier

REFERENCE_DIR = Path(__file__).parent / "reference"
TIER_SCORE = {"A": 1.0, "B": 0.85, "C": 0.6}


@dataclass
class Citation:
    id: str  # "<entity_type>:<entity_id>"
    entity_type: str
    entity_id: str
    label: str
    quality: float = 1.0  # source reliability, 0..1
    observed_at: str | None = None


@dataclass
class ToolContext:
    session: Session
    client_id: str | None
    cited: dict[str, Citation] = field(default_factory=dict)
    facts: list[dict[str, Any]] = field(default_factory=list)  # every tool result, for the reviewer
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def cite(self, c: Citation) -> str:
        self.cited.setdefault(c.id, c)
        return c.id


class ToolError(ValueError):
    pass


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    properties: dict[str, Any]
    fn: Callable[..., dict[str, Any]]

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "strict": True,
            "input_schema": {"type": "object", "properties": self.properties,
                             "required": list(self.properties), "additionalProperties": False},
        }

    def run(self, ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
        out = self.fn(ctx, **args)
        ctx.facts.append({"tool": self.name, "input": args, "result": out})
        return out


# --------------------------------------------------------------------------- helpers


def latest_profile(session: Session, client_id: str | None) -> DemandProfile | None:
    if not client_id:
        return None
    rows = session.execute(select(DemandProfile).where(DemandProfile.client_id == client_id)
                           .order_by(DemandProfile.version.desc())).scalars().all()
    return next((p for p in rows if p.status == "confirmed"), rows[0] if rows else None)


def _obs(session: Session, commodity: str, region: str | None = None) -> list[Observation]:
    stmt = select(Observation).where(Observation.status == "accepted", Observation.metric == "price",
                                     Observation.commodity_code == commodity.upper())
    if region:
        stmt = stmt.where(Observation.region == region.upper())
    return [o for o in session.execute(stmt.order_by(Observation.observed_at)).scalars() if o.value is not None
            and o.observed_at is not None]


def _tiers(session: Session) -> dict[str, str]:
    return {s.id: s.reliability_tier for s in session.execute(select(Source)).scalars()}


def _cite_obs(ctx: ToolContext, o: Observation, tiers: dict[str, str]) -> str:
    return ctx.cite(Citation(f"observation:{o.id}", "observation", o.id,
                             f"{o.commodity_code} {o.region} {o.value:.2f} {o.currency}/{o.unit} on {o.observed_at.date()}",
                             TIER_SCORE.get(tiers.get(o.source_id, "B"), 0.85), o.observed_at.isoformat()))


def _pct(a: float, b: float) -> float:
    return round((a - b) / b * 100, 2) if b else 0.0


def _before(points: list[Observation], latest: Observation, days: int) -> Observation | None:
    cutoff = latest.observed_at - timedelta(days=days)
    earlier = [o for o in points if o.observed_at <= cutoff]
    return earlier[-1] if earlier else None


def region_summary(ctx: ToolContext, points: list[Observation], tiers: dict[str, str]) -> dict[str, Any]:
    latest = points[-1]
    values = [o.value for o in points]
    out: dict[str, Any] = {
        "n": len(points),
        "currency": latest.currency, "unit": latest.unit,
        "latest": {"value": round(latest.value, 2), "date": latest.observed_at.date().isoformat(),
                   "citation": _cite_obs(ctx, latest, tiers)},
        "min": round(min(values), 2), "max": round(max(values), 2), "mean": round(statistics.fmean(values), 2),
        "days_since_latest": (ctx.now - latest.observed_at).days,
    }
    for label, days in (("change_4w", 28), ("change_12w", 84)):
        prev = _before(points, latest, days)
        out[label] = None if prev is None else {
            "pct": _pct(latest.value, prev.value), "from_value": round(prev.value, 2),
            "from_date": prev.observed_at.date().isoformat(), "citation": _cite_obs(ctx, prev, tiers)}
    moves = [_pct(b.value, a.value) for a, b in zip(points, points[1:])]
    out["volatility_pct"] = round(statistics.pstdev(moves), 2) if len(moves) >= 2 else None
    return out


# --------------------------------------------------------------------------- tool functions


def get_demand_profile(ctx: ToolContext) -> dict[str, Any]:
    p = latest_profile(ctx.session, ctx.client_id)
    if p is None:
        raise ToolError("This client has no demand profile")
    cid = ctx.cite(Citation(f"demand_profile:{p.id}", "demand_profile", p.id, f"demand profile v{p.version} ({p.status})"))
    return {"citation": cid, "version": p.version, "status": p.status, "profile": p.data}


def get_price_summary(ctx: ToolContext, commodity: str) -> dict[str, Any]:
    tiers = _tiers(ctx.session)
    by_region: dict[str, list[Observation]] = {}
    for o in _obs(ctx.session, commodity):
        by_region.setdefault(o.region or "(none)", []).append(o)
    if not by_region:
        return {"commodity": commodity.upper(), "regions": {}, "note": "No accepted price observations"}
    return {"commodity": commodity.upper(), "as_of": ctx.now.date().isoformat(),
            "regions": {r: region_summary(ctx, pts, tiers) for r, pts in sorted(by_region.items())}}


def get_price_history(ctx: ToolContext, commodity: str, region: str) -> dict[str, Any]:
    tiers = _tiers(ctx.session)
    pts = _obs(ctx.session, commodity, region)
    return {"commodity": commodity.upper(), "region": region.upper(),
            "points": [{"date": o.observed_at.date().isoformat(), "value": round(o.value, 2),
                        "currency": o.currency, "unit": o.unit, "citation": _cite_obs(ctx, o, tiers)} for o in pts]}


def list_suppliers(ctx: ToolContext, commodity: str | None) -> dict[str, Any]:
    rows = ctx.session.execute(select(Supplier).order_by(Supplier.legal_name)).scalars().all()
    if commodity:
        rows = [s for s in rows if commodity.upper() in s.commodity_codes]
    out = []
    for s in rows:
        cid = ctx.cite(Citation(f"supplier:{s.id}", "supplier", s.id, s.legal_name, 0.8))
        out.append({"citation": cid, "legal_name": s.legal_name, "country": s.country, "province": s.province,
                    "status": s.status, "certifications": s.certifications, "commodities": s.commodity_codes,
                    "risk_flags": s.risk_flags})
    return {"commodity": commodity.upper() if commodity else None, "suppliers": out}


def _reference() -> dict[str, Any]:
    return json.loads((REFERENCE_DIR / "compliance.json").read_text(encoding="utf-8"))


def get_compliance_reference(ctx: ToolContext, origin_country: str, hs_code: str | None) -> dict[str, Any]:
    ref = _reference()
    origin = origin_country.upper()
    entry = ref["origins"].get(origin)
    hs = (hs_code or "")[:4]
    out: dict[str, Any] = {"origin": origin, "hs_code": hs_code, "dataset": ref["dataset"], "as_of": ref["as_of"]}
    if entry is None:
        out["found"] = False
        return out
    cid = ctx.cite(Citation(f"reference_data:compliance-{origin}", "reference_data", f"compliance-{origin}",
                            f"{ref['dataset']} entry for {origin} (as of {ref['as_of']})", 0.6))
    out.update({"found": True, "citation": cid, "sanctions_status": entry["sanctions_status"],
                "trade_agreement": entry.get("trade_agreement"), "notes": entry.get("notes", []),
                "tariff": entry.get("tariffs", {}).get(hs) or entry.get("tariffs", {}).get("default")})
    return out


def compute_cost_exposure(ctx: ToolContext, commodity: str) -> dict[str, Any]:
    prof = get_demand_profile(ctx)
    line = next((ln for ln in prof["profile"]["demand_lines"] if ln["commodity_code"] == commodity.upper()), None)
    if line is None:
        raise ToolError(f"{commodity} is not one of this client's demand lines")
    summary = get_price_summary(ctx, commodity)
    target = (line.get("target_price") or {}).get("max")
    volume = line.get("annual_volume")
    regions = {}
    for r, s in summary["regions"].items():
        latest = s["latest"]["value"]
        gap = round(latest - target, 2) if target is not None else None
        regions[r] = {"latest": latest, "latest_citation": s["latest"]["citation"], "target_max": target,
                      "gap_per_unit": gap, "gap_pct": _pct(latest, target) if target else None,
                      "annual_exposure_if_all_bought_here": round(gap * volume, 2) if gap is not None and volume else None}
    return {"commodity": commodity.upper(), "profile_citation": prof["citation"], "annual_volume": volume,
            "unit": line.get("unit"), "target_currency": (line.get("target_price") or {}).get("currency"),
            "regions": regions,
            "method": "gap = latest regional price - target max; exposure = gap x annual volume (illustrative, "
                      "ignores freight, duty and FX: see landed-cost scenarios)"}


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("get_demand_profile", "The client's current demand profile: company, demand lines, geography, "
         "commercial terms, compliance needs, goals and authority.", {}, get_demand_profile),
    Tool("get_price_summary", "Per-region price summary for one commodity from accepted observations: latest value, "
         "4- and 12-week change, min/max/mean, volatility and staleness, with citation ids.",
         {"commodity": {"type": "string", "description": "Commodity code, e.g. UREA"}}, get_price_summary),
    Tool("get_price_history", "Every accepted price observation for one commodity in one region, oldest first.",
         {"commodity": {"type": "string"}, "region": {"type": "string", "description": "Region code, e.g. ON"}},
         get_price_history),
    Tool("list_suppliers", "Registered suppliers, optionally only those offering one commodity: country, status, "
         "certifications and risk flags.",
         {"commodity": {"type": ["string", "null"], "description": "Commodity code, or null for all"}}, list_suppliers),
    Tool("get_compliance_reference", "Illustrative compliance reference entry for an origin country: sanctions status, "
         "trade agreement, tariff for the HS heading, notes. Verify against official sources before relying on it.",
         {"origin_country": {"type": "string", "description": "ISO alpha-2"},
          "hs_code": {"type": ["string", "null"]}}, get_compliance_reference),
    Tool("compute_cost_exposure", "Gap between latest regional prices and the client's target price for one commodity, "
         "and the annual cost exposure that implies.", {"commodity": {"type": "string"}}, compute_cost_exposure),
]}
