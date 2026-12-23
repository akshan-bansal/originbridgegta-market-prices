"""World Bank Commodity Price Data ("Pink Sheet"): monthly urea and potassium chloride, USD per metric tonne.

The workbook URL changes with each monthly release; the current one is listed on
https://www.worldbank.org/en/research/commodity-markets. Pass `url` to use a newer release.
"""

from __future__ import annotations

import io
import re
from typing import Any

from sqlalchemy.orm import Session

from iaes.data.connectors.base import Connector, Fetcher, ensure_commodity, ensure_source, ingest_rows, month_end, \
    register

URL = ("https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/"
       "CMO-Historical-Data-Monthly.xlsx")
SHEET = "Monthly Prices"
# Workbook column label (trimmed, without footnote stars) -> our commodity code, HS heading, basis note
SERIES = {
    "Urea": ("UREA", "Urea", "3102.10", "Urea, prill spot f.o.b. Middle East (from March 2022)"),
    "Potassium chloride": ("POTASH", "Potash (potassium chloride)", "3104.20",
                           "Potassium chloride, Brazil CFR granular spot (from January 2020)"),
}
LICENCE = ("World Bank Terms of Use for Datasets (https://www.worldbank.org/en/about/legal/terms-of-use-for-datasets): "
           "use with attribution to the World Bank, Commodity Price Data (Pink Sheet). Fertilizer series are compiled "
           "from third-party sources (Bloomberg, Green Markets), which may carry their own terms: confirm commercial-"
           "use terms before redistributing to clients.")
_MONTH = re.compile(r"^(\d{4})M(\d{2})$")


def parse(content: bytes, months: int = 12) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    ws = load_workbook(io.BytesIO(content), read_only=True, data_only=True)[SHEET]
    rows = list(ws.iter_rows(values_only=True))
    header_idx = next(i for i, r in enumerate(rows[:12]) if r and any(str(v or "").strip().startswith("Urea")
                                                                         for v in r))
    header = [re.sub(r"\*+", "", str(h or "")).strip() for h in rows[header_idx]]
    units = rows[header_idx + 1]
    cols = {name: header.index(name) for name in SERIES if name in header}
    missing = set(SERIES) - set(cols)
    if missing:
        raise ValueError(f"World Bank workbook layout changed: columns {sorted(missing)} not found")
    data = [r for r in rows[header_idx + 2:] if r and r[0] and _MONTH.match(str(r[0]))]
    out = []
    for r in data[-months:]:
        y, m = map(int, _MONTH.match(str(r[0])).groups())  # type: ignore[union-attr]
        for name, col in cols.items():
            v = r[col]
            if not isinstance(v, (int, float)):
                continue  # '…' = not available
            code, _, _, basis = SERIES[name]
            unit = str(units[col] or "($/mt)")
            out.append({"commodity": code, "region": "INTL", "metric": "price", "value": float(v), "unit": "mt",
                        "currency": "USD", "observed_at": month_end(y, m).date().isoformat(),
                        "series": f"World Bank CMO {r[0]} {name} {unit.strip()}: {basis}"})
    return out


def run(session: Session, fetcher: Fetcher, actor: str, *, url: str | None = None, months: int = 12,
        **_: Any) -> dict[str, Any]:
    c = CONNECTOR
    src = ensure_source(session, c, actor)
    for name, (code, title, hs, basis) in SERIES.items():
        ensure_commodity(session, code, title, "t", "fertilizer", actor, hs_code=hs)
    f = fetcher.get(url or URL)
    return ingest_rows(session, c, src, [f], parse(f.content, int(months)), actor)


CONNECTOR = register(Connector(
    key="worldbank_pink_sheet", title="World Bank Pink Sheet (monthly)", source_name="World Bank Pink Sheet",
    url="https://www.worldbank.org/en/research/commodity-markets", licence=LICENCE, cadence_days=30, run=run,
    loads="observations: UREA and POTASH, region INTL, USD/t, monthly",
    description="International fertilizer benchmarks: urea (FOB Middle East) and potassium chloride (CFR Brazil).",
    params={"url": "Workbook URL (default: the December 2026 release)", "months": "Months to load (default 12)"}))
