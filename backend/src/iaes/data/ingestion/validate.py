"""Validation rules for normalised observation rows.

Severity "error" quarantines the row; "warning" accepts it with the issue
attached. Nothing is dropped: quarantined rows wait for human review.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iaes.config import Settings
from iaes.data.ingestion.normalise import issue
from iaes.data.ingestion import crosscheck
from iaes.data.models import Commodity, Observation, Source, utcnow

VALIDATOR_VERSION = "1.1"

# Issues a reviewer may override (the data is complete, just unusual).
# Structural problems (missing/unparseable fields, unknown commodity) can only be rejected.
OVERRIDABLE = {"outlier", "stale", "duplicate_existing", "conflicting_existing", "date_in_future",
               "source_disagreement"}


@dataclass
class Row:
    commodity_code: str | None = None
    region: str | None = None
    metric: str = "price"
    value: float | None = None
    unit: str | None = None
    currency: str | None = None
    observed_at: datetime | None = None
    issues: list[dict[str, Any]] = field(default_factory=list)
    cross_check: dict[str, Any] | None = None

    @property
    def has_errors(self) -> bool:
        return any(i["severity"] == "error" for i in self.issues)

    def key(self) -> tuple:
        return (self.commodity_code, self.region, self.metric, self.currency, self.observed_at)


class Validator:
    def __init__(self, session: Session, settings: Settings, source_id: str, *, history_ok: bool = False):
        self.session = session
        self.settings = settings
        self.source_id = source_id
        # Official historical series loaded by a connector: old dates are expected, not stale.
        self.history_ok = history_ok
        self._commodities: dict[str, Commodity | None] = {}
        self._batch_keys: set[tuple] = set()
        self._source: Source | None = None
        self._enforced: set[str] | None = None

    def commodity(self, code: str) -> Commodity | None:
        if code not in self._commodities:
            self._commodities[code] = self.session.execute(
                select(Commodity).where(Commodity.code == code)
            ).scalar_one_or_none()
        return self._commodities[code]

    # -- rules ---------------------------------------------------------------

    def check_required(self, row: Row) -> None:
        for name in ("commodity_code", "value", "observed_at"):
            if getattr(row, name) is None and not any(i.get("field") == name for i in row.issues):
                row.issues.append(issue("missing_field", f"Required field '{name}' is missing", field=name))
        if row.metric == "price" and row.currency is None and not any(i.get("field") == "currency" for i in row.issues):
            row.issues.append(issue("missing_field", "Price rows need a currency", field="currency"))
        if row.metric not in ("price", "volume", "index"):
            row.issues.append(issue("metric_unknown", f"Metric '{row.metric}' must be price, volume or index",
                                    field="metric"))

    def check_range(self, row: Row) -> None:
        if row.value is not None and row.value <= 0:
            row.issues.append(issue("value_out_of_range", f"Value {row.value} must be positive", field="value"))

    def check_dates(self, row: Row) -> None:
        if row.observed_at is None:
            return
        now = utcnow()
        if row.observed_at > now + timedelta(days=1):
            row.issues.append(issue("date_in_future", f"Observation date {row.observed_at.date()} is in the future",
                                    field="observed_at"))
        elif row.observed_at < now - timedelta(days=self.settings.staleness_days):
            if self.history_ok:
                row.issues.append(issue("historical", f"Older than {self.settings.staleness_days} days: loaded as "
                                        "history from an official series", severity="warning", field="observed_at"))
                return
            row.issues.append(issue("stale", f"Observation is older than {self.settings.staleness_days} days",
                                    field="observed_at"))

    def check_duplicates(self, row: Row, commodity: Commodity) -> None:
        key = row.key()
        if key in self._batch_keys:
            row.issues.append(issue("duplicate_in_batch", "Same commodity/region/date/currency appears earlier in this file"))
            return
        self._batch_keys.add(key)
        stmt = select(Observation).where(
            Observation.commodity_id == commodity.id,
            Observation.region == row.region if row.region is not None else Observation.region.is_(None),
            Observation.metric == row.metric,
            Observation.observed_at == row.observed_at,
            Observation.source_id == self.source_id,
            Observation.status == "accepted",
        )
        if row.currency is not None:
            stmt = stmt.where(Observation.currency == row.currency)
        existing = self.session.execute(stmt.limit(1)).scalar_one_or_none()
        if existing is not None:
            if existing.value is not None and row.value is not None and abs(existing.value - row.value) < 1e-9:
                row.issues.append(issue("duplicate_existing", f"Already stored as observation {existing.id}"))
            else:
                row.issues.append(issue("conflicting_existing",
                                        f"Same source already reported {existing.value} for this date (observation {existing.id})"))

    def check_outlier(self, row: Row, commodity: Commodity) -> None:
        if row.value is None:
            return
        stmt = (
            select(Observation.value)
            .where(
                Observation.commodity_id == commodity.id,
                Observation.metric == row.metric,
                Observation.status == "accepted",
                Observation.region == row.region if row.region is not None else Observation.region.is_(None),
            )
            .order_by(Observation.observed_at.desc())
            .limit(50)
        )
        if row.currency is not None:
            stmt = stmt.where(Observation.currency == row.currency)
        history = [v for v in self.session.execute(stmt).scalars() if v is not None]
        if len(history) < self.settings.outlier_min_history:
            return
        med = statistics.median(history)
        if med <= 0:
            return
        rel = abs(row.value - med) / med
        if rel < self.settings.outlier_min_rel_dev:
            return
        mad = statistics.median(abs(v - med) for v in history)
        z = 0.6745 * (row.value - med) / mad if mad > 0 else float("inf")
        if abs(z) > self.settings.outlier_z:
            row.issues.append(issue("outlier", f"Value {row.value:g} is {rel:.0%} from the recent median {med:g} "
                                               f"(robust z={z:.1f}, n={len(history)})", field="value"))

    def validate(self, row: Row) -> Commodity | None:
        self.check_required(row)
        self.check_range(row)
        self.check_dates(row)
        commodity = None
        if row.commodity_code is not None:
            commodity = self.commodity(row.commodity_code)
            if commodity is None:
                row.issues.append(issue("commodity_unknown",
                                        f"Commodity '{row.commodity_code}' is not in the registry", field="commodity_code"))
        if commodity is not None and row.value is not None and row.observed_at is not None:
            self.check_duplicates(row, commodity)
            if not row.has_errors:
                self.check_outlier(row, commodity)
            structural = [i for i in row.issues if i["severity"] == "error" and i["code"] not in OVERRIDABLE]
            if not structural and row.metric in crosscheck.METRICS:
                self.check_second_source(row)
        return commodity

    def check_second_source(self, row: Row) -> None:
        if self._source is None:
            self._source = self.session.get(Source, self.source_id)
            self._enforced = crosscheck.enforced_commodities(self.session)
        assert self._source is not None and self._enforced is not None
        res = crosscheck.check(self.session, source=self._source, code=row.commodity_code or "", region=row.region,
                               metric=row.metric, value=row.value or 0.0, currency=row.currency,
                               observed_at=row.observed_at)  # type: ignore[arg-type]
        res["enforced"] = row.commodity_code in self._enforced
        row.cross_check = res
        if res["status"] == "agrees":
            # A second source moved the same way: an outlier flag on this row is corroborated, not an error.
            for i in row.issues:
                if i["code"] == "outlier" and i["severity"] == "error":
                    i["severity"] = "warning"
                    i["message"] += f" (corroborated by {res['compared_with'][0]['source']}: within the "
                    i["message"] += f"±{res['band']:g} {'%' if res['basis'] == 'level' else 'pts'} band)"
        if res["status"] != "disagrees":
            return
        other = res["compared_with"][0]["source"] if res["compared_with"] else "another source"
        if res["basis"] == "level":
            msg = (f"{res['diff']:+.1f}% vs {other} ({res['compared_with'][0]['value']:g} on "
                   f"{res['compared_with'][0]['observed_at']}); band ±{res['band']:g}%")
        else:
            msg = (f"Moved {res['row_move_pct']:+.1f}% while other sources moved {res['other_move_pct']:+.1f}% over "
                   f"the same dates ({res['diff']:+.1f} pts; band ±{res['band']:g} pts)")
        if res["enforced"]:
            row.issues.append(issue("source_disagreement", msg, field="value"))
        else:
            row.issues.append(issue("source_disagreement", msg + ". Not enforced: no deployment enables C21 for "
                                    "this commodity", severity="warning", field="value"))
