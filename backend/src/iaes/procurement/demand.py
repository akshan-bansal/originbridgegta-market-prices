"""Demand intelligence (C19): a demand outlook per commodity and province from three signals.

1. Official trend: Statistics Canada fertilizer shipments by nutrient (N for urea, K2O for potash), latest
   fertilizer year vs the year before, per province.
2. Wholesale signal: the 12-week move of accepted provincial prices (rising prices with steady supply suggest
   firm demand; falling prices suggest soft demand).
3. The client's own sales (uploaded SKU lines): last 3 months vs the same months a year earlier, per province.

Each signal is scored -1 (down) / 0 (flat) / +1 (up) against a threshold, combined with fixed weights, and the
confidence reflects how many signals exist and whether they agree. Every figure carries a citation id.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.ingestion.normalise import UNIT_KG, norm_datetime, norm_region, norm_unit
from iaes.data.models import Client, ClientSalesRecord, Observation, new_id
from iaes.procurement import common as C

METHOD_VERSION = "1.0"
NUTRIENT = {"UREA": "FERT_N", "POTASH": "FERT_K2O", "AMMONIA": "FERT_N", "UAN": "FERT_N"}
WEIGHTS = {"official_trend": 0.4, "wholesale_signal": 0.25, "client_sales": 0.35}
THRESHOLD_PCT = {"official_trend": 3.0, "wholesale_signal": 5.0, "client_sales": 5.0}
DEFAULT_REGIONS = ("ON", "SK", "AB")


def _pct(a: float, b: float) -> float | None:
    return round((a - b) / b * 100, 2) if b else None


def _score(name: str, pct: float | None) -> int | None:
    if pct is None:
        return None
    t = THRESHOLD_PCT[name]
    return 1 if pct > t else -1 if pct < -t else 0


def official_trend(session: Session, commodity: str, region: str) -> dict[str, Any] | None:
    code = NUTRIENT.get(commodity.upper())
    if not code:
        return None
    pts = list(session.execute(select(Observation).where(
        Observation.commodity_code == code, Observation.region == region, Observation.metric == "volume",
        Observation.status == "accepted").order_by(Observation.observed_at)).scalars())
    if len(pts) < 2:
        return None
    a, b = pts[-2], pts[-1]
    return {"signal": "official_trend", "series": code, "pct": _pct(b.value, a.value),
            "latest": {"value": b.value, "unit": b.unit, "period_end": b.observed_at.date().isoformat(),
                       "citation": f"observation:{b.id}"},
            "previous": {"value": a.value, "period_end": a.observed_at.date().isoformat(),
                         "citation": f"observation:{a.id}"},
            "history": [{"period_end": o.observed_at.date().isoformat(), "value": o.value,
                         "citation": f"observation:{o.id}"} for o in pts[-6:]],
            "label": f"StatCan fertilizer shipments ({'N' if code == 'FERT_N' else 'K2O'} nutrient), fertilizer year "
                     f"to {b.observed_at:%b %Y} vs year before"}


def wholesale_signal(session: Session, commodity: str, region: str) -> dict[str, Any] | None:
    pts = [o for o in session.execute(select(Observation).where(
        Observation.commodity_code == commodity.upper(), Observation.region == region,
        Observation.metric == "price", Observation.status == "accepted").order_by(Observation.observed_at)).scalars()
        if o.value is not None]
    if len(pts) < 2:
        return None
    latest = pts[-1]
    earlier = [o for o in pts if (latest.observed_at - o.observed_at).days >= 84]
    prev = earlier[-1] if earlier else pts[0]
    return {"signal": "wholesale_signal", "pct": _pct(latest.value, prev.value),
            "latest": {"value": latest.value, "currency": latest.currency, "unit": latest.unit,
                       "date": latest.observed_at.date().isoformat(), "citation": f"observation:{latest.id}"},
            "previous": {"value": prev.value, "date": prev.observed_at.date().isoformat(),
                         "citation": f"observation:{prev.id}"},
            "label": f"Provincial price move {prev.observed_at.date()} to {latest.observed_at.date()}"}


def client_sales(session: Session, client_id: str | None, commodity: str, region: str) -> dict[str, Any] | None:
    if not client_id:
        return None
    rows = list(session.execute(select(ClientSalesRecord).where(
        ClientSalesRecord.client_id == client_id, ClientSalesRecord.commodity_code == commodity.upper(),
        ClientSalesRecord.region == region).order_by(ClientSalesRecord.period)).scalars())
    if not rows:
        return None
    by_month: dict[tuple[int, int], float] = {}
    for r in rows:
        k = (r.period.year, r.period.month)
        by_month[k] = by_month.get(k, 0.0) + r.quantity
    last = max(by_month)
    recent = [((last[0] * 12 + last[1] - 1 - i) // 12, (last[0] * 12 + last[1] - 1 - i) % 12 + 1) for i in range(3)]
    year_ago = [(y - 1, m) for y, m in recent]
    cur, prev = sum(by_month.get(k, 0) for k in recent), sum(by_month.get(k, 0) for k in year_ago)
    uploads = sorted({r.upload_id for r in rows})
    return {"signal": "client_sales", "pct": _pct(cur, prev) if prev else None,
            "recent_3m": round(cur, 1), "year_ago_3m": round(prev, 1), "unit": rows[0].unit,
            "months": [f"{y}-{m:02d}" for y, m in sorted(recent)],
            "skus": sorted({r.sku for r in rows}), "citations": [f"client_sales:{u}" for u in uploads],
            "label": f"Client sales, 3 months to {last[0]}-{last[1]:02d} vs a year earlier"}


def outlook(session: Session, commodity: str, *, client_id: str | None = None,
            regions: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
    """Demand outlook per region. Deterministic: the C19 agent explains it, it does not invent it."""
    commodity = commodity.upper()
    out = {"commodity": commodity, "method_version": METHOD_VERSION, "weights": WEIGHTS,
           "thresholds_pct": THRESHOLD_PCT, "regions": {}}
    for region in regions or DEFAULT_REGIONS:
        signals = [s for s in (official_trend(session, commodity, region), wholesale_signal(session, commodity, region),
                               client_sales(session, client_id, commodity, region)) if s]
        for s in signals:
            s["score"] = _score(s["signal"], s["pct"])
        scored = [s for s in signals if s["score"] is not None]
        if not scored:
            out["regions"][region] = {"direction": "unknown", "confidence": 0.0, "signals": signals,
                                      "note": "No demand signals for this region"}
            continue
        wsum = sum(WEIGHTS[s["signal"]] for s in scored)
        value = sum(WEIGHTS[s["signal"]] * s["score"] for s in scored) / wsum
        direction = "up" if value > 0.25 else "down" if value < -0.25 else "flat"
        agree = len({s["score"] for s in scored}) == 1
        coverage = wsum / sum(WEIGHTS.values())
        confidence = round(min(0.9, 0.3 + 0.45 * coverage + (0.15 if agree and len(scored) > 1 else 0)), 2)
        cites = []
        for s in signals:
            cites += s.get("citations") or [s["latest"]["citation"], s["previous"]["citation"]]
        out["regions"][region] = {"direction": direction, "score": round(value, 3), "confidence": confidence,
                                  "signals_agree": agree, "signals": signals, "citations": cites}
    return out


def outlook_line(o: dict[str, Any], region: str | None = None) -> str | None:
    """One-sentence summary for RFQs and match explanations."""
    regs = {region: o["regions"][region]} if region and region in o["regions"] else o["regions"]
    parts = [f"{r} {v['direction']} ({v['confidence']:.0%})" for r, v in regs.items() if v["direction"] != "unknown"]
    return f"C19 demand outlook for {o['commodity']}: " + ", ".join(parts) if parts else None


# --------------------------------------------------------------------------- client sales upload


def upload_sales(session: Session, client_id: str, data: bytes, *, filename: str, actor: str) -> dict[str, Any]:
    """CSV with sku, commodity, region (province), period (month or date), quantity, unit."""
    if session.get(Client, client_id) is None:
        raise LookupError(f"Client {client_id} not found")
    upload_id = new_id()
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    loaded, errors = 0, []
    for i, r in enumerate(rows, start=1):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        try:
            region, err = norm_region(r.get("region") or r.get("province"))
            if err or not region:
                raise ValueError(err or "region is required")
            period_raw = r.get("period") or r.get("month") or r.get("date")
            period_raw = f"{period_raw}-01" if period_raw and len(period_raw) == 7 else period_raw
            when, err = norm_datetime(period_raw)
            if err or when is None:
                raise ValueError(err or "period is required")
            qty = float((r.get("quantity") or "").replace(",", ""))
            unit, err = norm_unit(r.get("unit") or "t")
            if err or unit not in UNIT_KG:
                raise ValueError(err or f"unit '{unit}' is not a mass unit")
            qty_t = qty * UNIT_KG[unit] / 1000
            if not r.get("sku") or not r.get("commodity"):
                raise ValueError("sku and commodity are required")
        except (ValueError, TypeError) as e:
            errors.append({"row": i, "error": str(e)})
            continue
        rec = ClientSalesRecord(client_id=client_id, upload_id=upload_id, row_number=i, sku=r["sku"],
                                commodity_code=r["commodity"].upper(), region=region,
                                period=datetime(when.year, when.month, 1, tzinfo=UTC), quantity=qty_t, unit="t",
                                raw=r, uploaded_by=actor)
        session.add(rec)
        loaded += 1
    session.flush()
    provenance.record(session, entity_type="client_sales_upload", entity_id=upload_id,
                      derived_from=[provenance.ref("client", client_id, filename)],
                      transform="demand.sales_upload", transform_version=METHOD_VERSION,
                      details={"filename": filename, "rows": len(rows), "loaded": loaded, "errors": errors})
    audit.record(session, actor=actor, action="client_sales.uploaded", entity_type="client", entity_id=client_id,
                 after={"upload_id": upload_id, "filename": filename, "rows": len(rows), "loaded": loaded,
                        "errors": errors}, note="Client-private data: used only for this client's outlook")
    return {"upload_id": upload_id, "rows": len(rows), "loaded": loaded, "errors": errors}


def regions_for(session: Session, client_id: str | None) -> list[str]:
    if client_id:
        dep = C.approved_deployment(session, client_id)
        if dep:
            cfg = C.cap_config(dep, "C19")
            if cfg.get("regions"):
                return list(cfg["regions"])
    return list(DEFAULT_REGIONS)
