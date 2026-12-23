"""Trade & logistics (C20): HS checks, Canadian customs tariff duty, and freight from the client's own quotes and
rate sheets. Deterministic; the C20 agent and landed-cost scenarios (C11) both use these functions."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.ingestion.normalise import CURRENCIES, convert_price, norm_datetime
from iaes.data.models import Client, FreightRate, new_id
from iaes.procurement import common as C

TARIFF = "customs_tariff"


def _fmt(hs: str) -> str:
    d = "".join(ch for ch in hs if ch.isdigit())
    return f"{d[:4]}.{d[4:6]}.{d[6:8] or '00'}" if len(d) >= 6 else d


def tariff_item(hs_code: str | None) -> tuple[str, dict[str, Any]] | None:
    if not hs_code:
        return None
    items = C.reference(TARIFF)["items"]
    key = _fmt(hs_code)
    if key in items:
        return key, items[key]
    six = key[:7]
    return next(((k, v) for k, v in items.items() if k.startswith(six)), None)


def hs_check(commodity_code: str, commodity_name: str | None, hs_code: str | None) -> dict[str, Any]:
    """Is the client's HS code in the tariff, and does its description fit the commodity?"""
    found = tariff_item(hs_code)
    text = f"{commodity_code} {commodity_name or ''}".lower()
    suggested = next((k for k, v in C.reference(TARIFF)["items"].items()
                      if any(w in text for w in v["keywords"])), None)
    if found is None:
        return {"hs_code": hs_code, "status": "not_found" if hs_code else "missing", "suggested": suggested,
                "message": (f"HS {hs_code} is not in the tariff reference" if hs_code else "No HS code given")
                + (f"; {suggested} fits '{commodity_name or commodity_code}'" if suggested else "")}
    key, item = found
    fits = any(w in text for w in item["keywords"])
    return {"hs_code": hs_code, "tariff_item": key, "description": item["description"],
            "status": "ok" if fits else "mismatch", "suggested": None if fits else suggested,
            "message": (f"{key} ({item['description']}) fits the commodity" if fits else
                        f"{key} is '{item['description']}', which does not look like "
                        f"'{commodity_name or commodity_code}'" + (f"; consider {suggested}" if suggested else ""))}


def duty_for(origin: str, hs_code: str | None) -> dict[str, Any]:
    """Duty for goods of `origin` under the Canadian customs tariff (rate %, basis, and the reference to cite)."""
    ref = C.reference(TARIFF)
    origin = origin.upper()
    other = ref.get("other_measures", {}).get(origin)
    if origin == "CA":
        return {"rate_pct": 0.0, "basis": "domestic (no import duty)", "verified": True, "tariff_item": None,
                "ref": C.ref_link(TARIFF, "domestic origin: no import duty")}
    found = tariff_item(hs_code)
    treatment = ref["origin_treatment"].get(origin, ref["origin_treatment"]["default"])
    if found is None:
        return {"rate_pct": None, "basis": f"HS {hs_code or 'n/a'} not in the tariff reference", "verified": False,
                "tariff_item": None, "treatment": treatment, "ref": None}
    key, item = found
    rate = item["mfn_pct"]
    basis = f"Customs Tariff {key}: MFN {item['mfn']}; {treatment}"
    if other:
        rate += other["surtax_pct"]
        basis += f"; {other['note']}"
    return {"rate_pct": rate, "basis": basis, "verified": True, "tariff_item": key, "treatment": treatment,
            "other_measures": other, "ref": C.ref_link(TARIFF, f"{key} for origin {origin}: {rate}%")}


# --------------------------------------------------------------------------- client freight rates

FREIGHT_COLUMNS = {"carrier", "origin", "destination", "mode", "freight_per_t", "currency", "insurance_pct",
                   "port_fees_per_t", "inland_per_t", "transit_days", "valid_from", "valid_until", "unit"}


def _num(v: Any) -> float | None:
    if v in (None, ""):
        return None
    return float(str(v).replace(",", ""))


def upload_freight(session: Session, client_id: str, data: bytes, *, filename: str, actor: str) -> dict[str, Any]:
    """Load a client's freight quotes / rate sheet (CSV). Rows with problems are reported and skipped."""
    if session.get(Client, client_id) is None:
        raise LookupError(f"Client {client_id} not found")
    upload_id = new_id()
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    created, errors = [], []
    for i, r in enumerate(rows, start=1):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        try:
            unit = r.get("unit") or "t"
            per_t = convert_price(_num(r.get("freight_per_t")), unit, "t") if unit != "t" else _num(r.get("freight_per_t"))
            if per_t is None or per_t < 0:
                raise ValueError("freight_per_t is required and must be >= 0")
            cur = (r.get("currency") or "").upper()
            if cur not in CURRENCIES:
                raise ValueError(f"unknown currency '{cur}'")
            origin = (r.get("origin") or "").upper()
            if len(origin) != 2:
                raise ValueError("origin must be an ISO country code")
            if not r.get("destination"):
                raise ValueError("destination is required")
            fr = FreightRate(client_id=client_id, upload_id=upload_id, row_number=i, carrier=r.get("carrier") or None,
                             origin=origin, destination=r["destination"], mode=r.get("mode") or "unspecified",
                             freight_per_t=per_t, currency=cur, insurance_pct=_num(r.get("insurance_pct")),
                             port_fees_per_t=_num(r.get("port_fees_per_t")), inland_per_t=_num(r.get("inland_per_t")),
                             transit_days=int(_num(r.get("transit_days")) or 0) or None,
                             valid_from=norm_datetime(r.get("valid_from"))[0], valid_until=norm_datetime(r.get("valid_until"))[0],
                             raw=r, uploaded_by=actor)
        except (ValueError, TypeError) as e:
            errors.append({"row": i, "error": str(e)})
            continue
        session.add(fr)
        session.flush()
        provenance.record(session, entity_type="freight_rate", entity_id=fr.id,
                          derived_from=[provenance.ref("upload", upload_id, f"{filename} row {i}")],
                          transform="trade.freight_upload", transform_version="1.0", details={"raw": r})
        created.append(fr)
    audit.record(session, actor=actor, action="freight_rates.uploaded", entity_type="client", entity_id=client_id,
                 after={"upload_id": upload_id, "filename": filename, "rows": len(rows), "loaded": len(created),
                        "errors": errors})
    return {"upload_id": upload_id, "rows": len(rows), "loaded": len(created), "errors": errors}


def freight_rates(session: Session, client_id: str) -> list[FreightRate]:
    return list(session.execute(select(FreightRate).where(FreightRate.client_id == client_id)
                                .order_by(FreightRate.created_at)).scalars())


def freight_for(session: Session, client_id: str, origin: str, destination: str,
                when: datetime | None = None) -> FreightRate | None:
    """Cheapest valid client rate for the lane (by freight + port + inland in its own currency); newest wins ties."""
    when = when or C.now()
    best = None
    for fr in freight_rates(session, client_id):
        if fr.origin != origin.upper() or fr.destination != destination:
            continue
        if (fr.valid_from and fr.valid_from > when) or (fr.valid_until and fr.valid_until < when):
            continue
        total = fr.freight_per_t + (fr.port_fees_per_t or 0) + (fr.inland_per_t or 0)
        if best is None or total < best[0] or (total == best[0] and fr.created_at > best[1].created_at):
            best = (total, fr)
    return best[1] if best else None


def freight_dict(fr: FreightRate) -> dict[str, Any]:
    return {"id": fr.id, "carrier": fr.carrier, "origin": fr.origin, "destination": fr.destination, "mode": fr.mode,
            "freight_per_t": fr.freight_per_t, "currency": fr.currency, "insurance_pct": fr.insurance_pct,
            "port_fees_per_t": fr.port_fees_per_t, "inland_per_t": fr.inland_per_t, "transit_days": fr.transit_days,
            "valid_from": fr.valid_from.date().isoformat() if fr.valid_from else None,
            "valid_until": fr.valid_until.date().isoformat() if fr.valid_until else None,
            "upload_id": fr.upload_id, "row_number": fr.row_number}


def c20_enabled(session: Session, client_id: str | None) -> bool:
    if not client_id:
        return False
    dep = C.approved_deployment(session, client_id)
    return bool(dep and any(c["id"] == "C20" for c in dep.capabilities))
