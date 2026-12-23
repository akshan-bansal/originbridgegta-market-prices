"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Observations older than this are quarantined as stale.
    staleness_days: int
    # Robust z-score above which an observation is quarantined as an outlier.
    outlier_z: float
    # Minimum accepted history points before outlier checks apply.
    outlier_min_history: int
    # A value must also differ from the median by at least this fraction to be an outlier,
    # so normal trends over a short, tight history are not quarantined.
    outlier_min_rel_dev: float


def get_settings() -> Settings:
    return Settings(
        database_url=os.environ.get("IAES_DATABASE_URL", "sqlite:///./iaes.db"),
        staleness_days=int(os.environ.get("IAES_STALENESS_DAYS", "365")),
        outlier_z=float(os.environ.get("IAES_OUTLIER_Z", "4.0")),
        outlier_min_history=int(os.environ.get("IAES_OUTLIER_MIN_HISTORY", "5")),
        outlier_min_rel_dev=float(os.environ.get("IAES_OUTLIER_MIN_REL_DEV", "0.15")),
    )
