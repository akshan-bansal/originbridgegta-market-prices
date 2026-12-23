"""Second-source price cross-check (C21).

Each new price (or price-index) row is compared with what a *different* source says for the same commodity:

- **level**: same commodity, same region, both prices. Compared after converting currency (FX nearest the date)
  and unit (already canonical). Disagreement = relative difference beyond `level_band_pct`.
- **move**: the bases differ (an international benchmark vs a provincial delivered price, or a price index used as a
  proxy). Levels are not comparable, so the row's move since its own previous observation is compared with the other
  series' move over the same dates. Disagreement = difference beyond `move_band_pts` percentage points (median of the
  other series' moves when there are several).

A commodity/region with no other source is labelled `single_source` (never quarantined for that). The result is
stored on the observation; it only quarantines (`source_disagreement`, overridable with a note) when an approved
deployment enables C21 for that commodity. Otherwise the disagreement is attached as a warning.
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.data.models import ClientDeployment, FxRate, Observation, Source

CONFIG_PATH = Path(__file__).resolve().parents[1] / "reference" / "cross_check.json"
METRICS = ("price", "index")


@lru_cache
def config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def related_codes(code: str) -> set[str]:
    """Commodity codes another source may report for the same thing (itself and configured proxies, both ways)."""
    prox = config().get("proxies", {})
    out = {code, *prox.get(code, [])}
    out |= {k for k, v in prox.items() if code in v}
    return out


def band(commodity: str, source_a: str, source_b: str, kind: str) -> float:
    cfg = config()
    key = "level_band_pct" if kind == "level" else "move_band_pts"
    for b in cfg.get("bands", []):
        if b["commodity"] != commodity or key not in b:
            continue
        x, y = b["sources"]
        if (x in (source_a, "*") and y in (source_b, "*")) or (x in (source_b, "*") and y in (source_a, "*")):
            return float(b[key])
    return float(cfg["defaults"][key])


def enforced_commodities(session: Session) -> set[str]:
    """Commodities for which some client's latest approved deployment enables C21."""
    latest: dict[str, ClientDeployment] = {}
    for d in session.execute(select(ClientDeployment).where(ClientDeployment.status == "approved")
                             .order_by(ClientDeployment.version)).scalars():
        latest[d.client_id] = d
    out: set[str] = set()
    for d in latest.values():
        for c in d.capabilities:
            if c["id"] == "C21":
                out |= set(c.get("config", {}).get("commodities", []))
    return out


def fx_at(session: Session, base: str | None, quote: str | None, when: datetime) -> tuple[float, str | None] | None:
    """Rate base->quote nearest to `when` (direct or inverse). (1.0, None) for the same currency."""
    if not base or not quote or base == quote:
        return 1.0, None
    best: tuple[float, FxRate, bool] | None = None
    for b, q, inv in ((base, quote, False), (quote, base, True)):
        for r in session.execute(select(FxRate).where(FxRate.base == b, FxRate.quote == q)).scalars():
            gap = abs((r.as_of - when).total_seconds())
            if best is None or gap < best[0]:
                best = (gap, r, inv)
    if best is None:
        return None
    r = best[1]
    return (1 / r.rate if best[2] else r.rate), r.id


def _nearest(points: list[Observation], when: datetime, tol: timedelta) -> Observation | None:
    best = min(points, key=lambda o: abs(o.observed_at - when), default=None)
    return best if best is not None and abs(best.observed_at - when) <= tol else None


def _series(session: Session, codes: set[str], exclude_source: str, before: datetime) -> dict[tuple, list[Observation]]:
    rows = session.execute(select(Observation).where(
        Observation.commodity_code.in_(codes), Observation.status == "accepted", Observation.metric.in_(METRICS),
        Observation.source_id != exclude_source, Observation.value.is_not(None),
        Observation.observed_at <= before + timedelta(days=45)).order_by(Observation.observed_at)).scalars()
    out: dict[tuple, list[Observation]] = {}
    for o in rows:
        out.setdefault((o.source_id, o.commodity_code, o.region, o.metric, o.currency), []).append(o)
    return out


def check(session: Session, *, source: Source, code: str, region: str | None, metric: str, value: float,
          currency: str | None, observed_at: datetime) -> dict[str, Any]:
    """Compare one row with other sources. Returns the cross_check record (see module docstring)."""
    cfg = config()
    max_gap = timedelta(days=cfg["defaults"]["max_gap_days"])
    names = {s.id: s.name for s in session.execute(select(Source)).scalars()}
    series = _series(session, related_codes(code), source.id, observed_at)
    benchmarks = set(cfg.get("benchmark_regions", []))
    out: dict[str, Any] = {"version": cfg["version"], "status": "single_source", "compared_with": []}
    if not series:
        out["note"] = "No other source covers this commodity: labelled single-source, not quarantined."
        return out

    # 1. level: same commodity, region and metric (price), from another source
    if metric == "price":
        for key, pts in series.items():
            src, c, reg, met, cur = key
            if c != code or reg != region or met != "price":
                continue
            other = _nearest(pts, observed_at, max_gap)
            if other is None:
                continue
            fx = fx_at(session, cur, currency, other.observed_at)
            if fx is None:
                continue
            other_val = other.value * fx[0]
            diff = (value - other_val) / other_val * 100 if other_val else 0.0
            b = band(code, source.name, names.get(src, src), "level")
            out.update({"status": "disagrees" if abs(diff) > b else "agrees", "basis": "level", "band": b,
                        "diff": round(diff, 2), "unit": "pct",
                        "compared_with": [{"source": names.get(src, src), "observation_id": other.id,
                                           "value": round(other_val, 4), "currency": currency,
                                           "observed_at": other.observed_at.date().isoformat(),
                                           "fx_rate_id": fx[1]}]})
            return out

    # 2. move: the row's move since its own previous point vs the other series over the same dates
    own = session.execute(select(Observation).where(
        Observation.source_id == source.id, Observation.commodity_code == code, Observation.metric == metric,
        Observation.status == "accepted", Observation.value.is_not(None),
        Observation.observed_at < observed_at,
        Observation.region == region if region is not None else Observation.region.is_(None),
        Observation.currency == currency if currency is not None else Observation.currency.is_(None),
    ).order_by(Observation.observed_at.desc()).limit(1)).scalar_one_or_none()
    candidates = {k: v for k, v in series.items()
                  if k[2] == region or k[2] in benchmarks or region in benchmarks}
    if not candidates:
        out["note"] = "No other source covers this commodity in this region or as a benchmark: single-source."
        return out
    if own is None or not own.value:
        out.update({"status": "not_comparable", "note": "First point of this series: no move to compare yet."})
        return out
    d0, d1 = own.observed_at, observed_at
    tol = max(max_gap, (d1 - d0) / 2)
    row_move = (value / own.value - 1) * 100
    moves, compared, bands = [], [], []
    for (src, c, reg, met, cur), pts in candidates.items():
        a, b_ = _nearest(pts, d0, tol), _nearest(pts, d1, tol)
        if a is None or b_ is None or not a.value or a.id == b_.id:
            continue  # no points near both dates (e.g. a quarterly proxy against weekly prices)
        fa = fx_at(session, cur, currency, a.observed_at) if met == "price" and metric == "price" else (1.0, None)
        fb = fx_at(session, cur, currency, b_.observed_at) if met == "price" and metric == "price" else (1.0, None)
        if fa is None or fb is None:
            fa = fb = (1.0, None)  # no FX for these dates: compare the move in the source currency
        mv = (b_.value * fb[0] / (a.value * fa[0]) - 1) * 100
        moves.append(mv)
        bands.append(max(band(code, source.name, names.get(src, src), "move"),
                         band(c, source.name, names.get(src, src), "move")))
        compared.append({"source": names.get(src, src), "commodity": c, "region": reg,
                         "from_observation_id": a.id, "to_observation_id": b_.id,
                         "from": a.observed_at.date().isoformat(), "to": b_.observed_at.date().isoformat(),
                         "move_pct": round(mv, 2)})
    if not moves:
        out.update({"status": "not_comparable", "compared_with": [],
                    "note": f"Other sources have no points near {d0.date()} and {d1.date()}."})
        return out
    other_move = statistics.median(moves)
    diff = row_move - other_move
    b = max(bands)
    out.update({"status": "disagrees" if abs(diff) > b else "agrees", "basis": "move", "band": b,
                "diff": round(diff, 2), "unit": "pts", "row_move_pct": round(row_move, 2),
                "other_move_pct": round(other_move, 2), "previous_observation_id": own.id,
                "compared_with": compared})
    return out


def coverage(session: Session, commodity: str | None = None) -> list[dict[str, Any]]:
    """Every accepted price/index series with the sources that cover it, labelled single-source where only one does."""
    stmt = select(Observation.commodity_code, Observation.region, Observation.metric, Observation.source_id).where(
        Observation.status == "accepted", Observation.metric.in_(METRICS)).distinct()
    rows = session.execute(stmt).all()
    names = {s.id: s.name for s in session.execute(select(Source)).scalars()}
    benchmarks = set(config().get("benchmark_regions", []))
    out = []
    for code, region, metric, src in sorted({r for r in rows}, key=lambda r: (r[0] or "", r[1] or "", r[2])):
        if code is None:
            continue
        rel = related_codes(code)
        others = sorted({names.get(s, s) for c, reg, _m, s in rows
                         if s != src and c in rel and (reg == region or reg in benchmarks or region in benchmarks)})
        out.append({"commodity": code, "region": region, "metric": metric, "source": names.get(src, src),
                    "other_sources": others, "coverage": "multi-source" if others else "single-source"})
    if commodity:
        out = [r for r in out if r["commodity"] == commodity.upper()]
    return out
