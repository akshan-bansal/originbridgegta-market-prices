"""Statistics Canada Web Data Service (WDS).

- Table 18-10-0258-01, Farm input price index, quarterly (2012=100): nitrogen fertilizer index for ON, SK, AB.
  Loaded as metric 'index' under FIPI_NITROGEN, which the second-source check uses as a proxy for UREA moves.
- Table 32-10-0039-01, Fertilizer shipments to Canadian agriculture markets by nutrient, fertilizer year (July to
  June): nitrogen and potash (K2O) tonnes for ON, SK, AB, loaded as metric 'volume'. Used by C19 as a demand trend.

HS-level international merchandise trade (CIMT) is not available through WDS (only HS sections), so it is not
connected here.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from iaes.data.connectors.base import Connector, Fetcher, ensure_commodity, ensure_source, ingest_rows, month_end, \
    register

WDS = "https://www150.statcan.gc.ca/t1/wds/rest/getDataFromCubePidCoordAndLatestNPeriods"
LICENCE = ("Statistics Canada Open Licence (https://www.statcan.gc.ca/en/terms-conditions/open-licence): free use, "
           "including commercial, with the attribution 'Source: Statistics Canada' and the table number.")

FIPI_PID, SHIP_PID = 18100258, 32100039
FIPI_GEO = {8: "ON", 11: "SK", 12: "AB"}
FIPI_INDEX = {13: "FIPI_NITROGEN", 14: "FIPI_OTHER_FERT"}
SHIP_GEO = {5: "ON", 8: "SK", 9: "AB"}
SHIP_NUTRIENT = {1: "FERT_N", 3: "FERT_K2O"}
SHIP_PERIOD_JULY_JUNE = 4
COMMODITIES = {
    "FIPI_NITROGEN": ("Farm input price index: nitrogen fertilizers (2012=100)", "index", "price_index"),
    "FIPI_OTHER_FERT": ("Farm input price index: other fertilizers (2012=100)", "index", "price_index"),
    "FERT_N": ("Fertilizer shipments: nitrogen (N nutrient)", "t", "fertilizer_nutrient"),
    "FERT_K2O": ("Fertilizer shipments: potash (K2O nutrient)", "t", "fertilizer_nutrient"),
}


def _coord(*parts: int) -> str:
    return ".".join(str(p) for p in [*parts, *([0] * (10 - len(parts)))])


def fipi_request(latest_n: int = 8) -> list[dict[str, Any]]:
    return [{"productId": FIPI_PID, "coordinate": _coord(g, i), "latestN": latest_n}
            for g in FIPI_GEO for i in FIPI_INDEX]


def ship_request(latest_n: int = 6) -> list[dict[str, Any]]:
    return [{"productId": SHIP_PID, "coordinate": _coord(g, n, SHIP_PERIOD_JULY_JUNE), "latestN": latest_n}
            for g in SHIP_GEO for n in SHIP_NUTRIENT]


def _parts(coord: str) -> list[int]:
    return [int(x) for x in coord.split(".")]


def _end_of(raw: str) -> str:
    d = date.fromisoformat(raw)
    return month_end(d.year, d.month).date().isoformat()


def parse_fipi(content: bytes) -> list[dict[str, Any]]:
    out = []
    for item in json.loads(content):
        if item.get("status") != "SUCCESS":
            continue
        o = item["object"]
        g, i = _parts(o["coordinate"])[:2]
        for p in o["vectorDataPoint"]:
            if p.get("value") is None:
                continue  # suppressed or not available
            out.append({"commodity": FIPI_INDEX[i], "region": FIPI_GEO[g], "metric": "index", "value": p["value"],
                        "unit": "index", "observed_at": _end_of(p["refPerRaw"]),
                        "series": f"StatCan 18-10-0258-01 v{o['vectorId']} {p['refPer']} (quarter ending "
                                  f"{p['refPerRaw'][:7]})"})
    return out


def parse_ship(content: bytes) -> list[dict[str, Any]]:
    out = []
    for item in json.loads(content):
        if item.get("status") != "SUCCESS":
            continue
        o = item["object"]
        g, n = _parts(o["coordinate"])[:2]
        for p in o["vectorDataPoint"]:
            if p.get("value") is None:
                continue
            scale = 10 ** int(p.get("scalarFactorCode") or 0)
            end_raw = p.get("refPerRaw2") or p["refPerRaw"]
            out.append({"commodity": SHIP_NUTRIENT[n], "region": SHIP_GEO[g], "metric": "volume",
                        "value": float(p["value"]) * scale, "unit": "t", "observed_at": _end_of(end_raw),
                        "series": f"StatCan 32-10-0039-01 v{o['vectorId']} fertilizer year ending {end_raw[:7]}"})
    return out


def run(session: Session, fetcher: Fetcher, actor: str, *, latest_n: int | None = None, **_: Any) -> dict[str, Any]:
    c = CONNECTOR
    src = ensure_source(session, c, actor)
    for code, (name, unit, cat) in COMMODITIES.items():
        ensure_commodity(session, code, name, unit, cat, actor)
    f1 = fetcher.post(WDS, fipi_request(int(latest_n or 8)))
    f2 = fetcher.post(WDS, ship_request(int(latest_n or 6)))
    return ingest_rows(session, c, src, [f1, f2], parse_fipi(f1.content) + parse_ship(f2.content), actor)


CONNECTOR = register(Connector(
    key="statcan_wds", title="Statistics Canada WDS", source_name="Statistics Canada WDS",
    url="https://www.statcan.gc.ca/en/developers/wds", licence=LICENCE, cadence_days=30, run=run,
    loads="observations: nitrogen fertilizer price index (ON, SK, AB, quarterly) and N / K2O shipments by "
          "fertilizer year",
    description="Provincial farm-input price index and fertilizer shipments by nutrient.",
    params={"latest_n": "Periods per series (default 8 for the index, 6 for shipments)"}))
