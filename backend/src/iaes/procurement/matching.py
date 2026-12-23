"""Buyer-supplier matching (C13): ranked counterparts, each with the reasons behind its score."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data.models import Supplier
from iaes.mapping.profile import DemandProfileData
from iaes.procurement import common as C

WEIGHTS = {"status": 0.25, "certifications": 0.20, "origin": 0.15, "logistics": 0.25, "risk": 0.15}
STATUS_SCORE = {"approved": 1.0, "qualified": 0.8, "prospect": 0.5}


def _exclusion(sup: Supplier, data: DemandProfileData) -> str | None:
    if sup.status == "blocked":
        return "Supplier is blocked"
    if sup.country and C.sanctioned(sup.country):
        return f"Origin {sup.country} is under sanctions in the compliance reference"
    if sup.country and sup.country in data.geography.excluded_origins:
        return f"Client excludes origin {sup.country}"
    for restriction in data.compliance.sanctions_restrictions:
        if sup.country and sup.country.lower() in restriction.lower():
            return f"Client sanctions restriction: {restriction}"
    return None


def score_suppliers(session: Session, data: DemandProfileData, commodity: str) -> list[dict[str, Any]]:
    """Score every supplier of the commodity against the client's profile. Pure ranking, no side effects."""
    suppliers = [s for s in session.execute(select(Supplier).order_by(Supplier.legal_name)).scalars()
                 if commodity in (s.commodity_codes or [])]
    destinations = data.geography.destinations or list(C.reference("lanes")["destinations"])
    required = set(data.compliance.certifications)
    existing = {e.lower() for e in data.current_state.existing_suppliers}

    # Logistics: cheapest lane freight (converted at a nominal 1:1 only for ranking) and fastest transit.
    def lane_cost(country: str | None) -> tuple[float | None, int | None, str | None]:
        lanes = [C.lane(country, d) for d in destinations] if country else []
        lanes = [ln for ln in lanes if ln]
        if not lanes:
            return None, None, None
        best = min(lanes, key=lambda ln: ln["freight_per_t"] + ln["port_fees_per_t"] + ln["inland_per_t"])
        return (best["freight_per_t"] + best["port_fees_per_t"] + best["inland_per_t"], best["transit_days"],
                f"{best['mode']} to {best['destination']}")

    costs = {s.id: lane_cost(s.country) for s in suppliers}
    known = [c[0] for c in costs.values() if c[0] is not None]
    lo, hi = (min(known), max(known)) if known else (0, 0)

    out = []
    for s in suppliers:
        reasons: list[str] = []
        excluded = _exclusion(s, data)
        parts: dict[str, float] = {}
        parts["status"] = STATUS_SCORE.get(s.status, 0.3)
        reasons.append(f"status {s.status} ({parts['status']:.2f})")
        held = set(s.certifications or [])
        if required:
            parts["certifications"] = len(required & held) / len(required)
            missing = sorted(required - held)
            reasons.append("holds all required certifications" if not missing
                           else f"missing {', '.join(missing)}")
        else:
            parts["certifications"] = 1.0
            reasons.append("no certifications required" + (f"; holds {', '.join(sorted(held))}" if held else ""))
        if s.country in data.geography.origins:
            parts["origin"] = 1.0
            reasons.append(f"origin {s.country} is one the client already uses")
        elif s.country == data.geography.destination_country:
            parts["origin"] = 0.9
            reasons.append(f"domestic supply ({s.country}{'/' + s.province if s.province else ''})")
        else:
            parts["origin"] = 0.6
            reasons.append(f"origin {s.country} is new for the client")
        cost, days, route = costs[s.id]
        if cost is None:
            parts["logistics"] = 0.3
            reasons.append("no freight lane on file to the client's destinations")
        else:
            parts["logistics"] = 1.0 if hi == lo else 1.0 - 0.7 * (cost - lo) / (hi - lo)
            reasons.append(f"best route {route}, about {cost:.0f}/t logistics, {days} days")
        flags = list(s.risk_flags or [])
        parts["risk"] = max(0.0, 1.0 - 0.4 * len(flags))
        reasons.append("no risk flags" if not flags else f"risk flags: {', '.join(flags)}")
        if s.legal_name.lower() in existing:
            reasons.append("already an existing supplier")
        elif "single supplier" in " ".join(data.current_state.pain_points).lower():
            reasons.append("would reduce single-supplier dependency")
        total = sum(WEIGHTS[k] * v for k, v in parts.items())
        out.append({"supplier_id": s.id, "name": s.legal_name, "country": s.country, "status": s.status,
                    "score": 0.0 if excluded else round(total, 3), "parts": {k: round(v, 3) for k, v in parts.items()},
                    "excluded": excluded, "reasons": reasons, "citation": f"supplier:{s.id}"})
    out.sort(key=lambda m: (m["excluded"] is not None, -m["score"], m["name"]))
    rank = 0
    for m in out:
        if not m["excluded"]:
            rank += 1
            m["rank"] = rank
        else:
            m["rank"] = None
    return out


def score_buyers(data: DemandProfileData, commodity: str) -> list[dict[str, Any]]:
    """Seller side: rank buyers from the reference directory (fictional; no client's private data is used)."""
    origin = data.company.hq_country
    held = set(data.compliance.certifications)
    out = []
    for b in C.reference("buyers")["buyers"]:
        if commodity not in b["commodity_codes"]:
            continue
        reasons = [f"buys {commodity}, about {b['annual_volume_t']:,} t a year"]
        excluded = f"Buyer excludes origin {origin}" if origin in b["excluded_origins"] else None
        req = set(b["required_certifications"])
        cert = len(req & held) / len(req) if req else 1.0
        if req:
            reasons.append("you hold the certifications they require" if cert == 1.0
                           else f"they require {', '.join(sorted(req - held))}")
        region = 1.0 if b["province"] in data.geography.provinces else 0.6
        reasons.append(f"located in {b['province']}" + (", one of your regions" if region == 1.0 else ""))
        volume = min(1.0, b["annual_volume_t"] / 30000)
        score = 0.0 if excluded else round(0.4 * cert + 0.3 * region + 0.3 * volume, 3)
        out.append({"name": b["name"], "country": b["country"], "province": b["province"], "score": score,
                    "excluded": excluded, "reasons": reasons,
                    "citation": f"reference:{C.ref_id('buyers')}#{b['name']}"})
    out.sort(key=lambda m: (m["excluded"] is not None, -m["score"]))
    for n, m in enumerate((m for m in out if not m["excluded"]), start=1):
        m["rank"] = n
    for m in out:
        m.setdefault("rank", None)
    return out


def matches(session: Session, client_id: str, commodity: str) -> dict[str, Any]:
    dep = C.require_capability(session, client_id, "C13")
    _, data = C.client_profile(session, dep)
    C.demand_line(data, commodity)
    side = C.cap_config(dep, "C13").get("side") or ("find_buyers" if data.company.role != "buyer" else "find_suppliers")
    results = score_suppliers(session, data, commodity) if side == "find_suppliers" else score_buyers(data, commodity)
    demand_note = None
    if any(c["id"] == "C19" for c in dep.capabilities):  # C19 feeds C13: say how demand is moving
        from iaes.procurement import demand

        demand_note = demand.outlook_line(demand.outlook(session, commodity, client_id=client_id,
                                                         regions=demand.regions_for(session, client_id)))
    return {"client_id": client_id, "commodity": commodity, "side": side, "demand_outlook": demand_note, "weights": WEIGHTS if side == "find_suppliers"
            else {"certifications": 0.4, "region": 0.3, "volume": 0.3}, "matches": results,
            "basis": f"deployment v{dep.version}; lanes {C.ref_id('lanes')}; compliance {C.ref_id('compliance')}"}
