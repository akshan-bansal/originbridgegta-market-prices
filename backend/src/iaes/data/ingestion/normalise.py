"""Normalisation: column aliases, region codes, units, currencies, dates and numbers.

Each function returns (value, issue_or_None) so the validator can report
exactly why a row could not be normalised.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

NORMALISER_VERSION = "1.0"

COLUMN_ALIASES: dict[str, str] = {
    "commodity": "commodity_code", "commodity_code": "commodity_code", "product": "commodity_code",
    "code": "commodity_code",
    "region": "region", "province": "region", "state": "region", "location": "region",
    "value": "value", "price": "value", "amount": "value", "volume": "value",
    "unit": "unit", "uom": "unit",
    "currency": "currency", "ccy": "currency",
    "observed_at": "observed_at", "date": "observed_at", "as_of": "observed_at", "timestamp": "observed_at",
    "metric": "metric",
    "series": "series",
}

# Canadian provinces/territories by name (extend per engagement).
REGION_NAMES: dict[str, str] = {
    "ontario": "ON", "quebec": "QC", "québec": "QC", "british columbia": "BC", "alberta": "AB",
    "saskatchewan": "SK", "manitoba": "MB", "nova scotia": "NS", "new brunswick": "NB",
    "newfoundland and labrador": "NL", "prince edward island": "PE", "northwest territories": "NT",
    "nunavut": "NU", "yukon": "YT",
}
KNOWN_REGION_CODES = set(REGION_NAMES.values())

# Mass units, expressed in kilograms.
UNIT_KG: dict[str, float] = {
    "kg": 1.0, "t": 1000.0, "mt": 1000.0, "tonne": 1000.0, "tonnes": 1000.0, "metric ton": 1000.0,
    "lb": 0.45359237, "lbs": 0.45359237, "st": 907.18474, "short ton": 907.18474,
    "lt": 1016.0469088, "long ton": 1016.0469088, "g": 0.001,
}
UNIT_CANON = {"tonne": "t", "tonnes": "t", "metric ton": "t", "mt": "t", "lbs": "lb", "short ton": "st", "long ton": "lt"}

CURRENCIES = {
    "USD", "CAD", "EUR", "GBP", "CNY", "JPY", "AUD", "INR", "BRL", "MXN", "CHF", "SGD", "HKD", "KRW",
    "ZAR", "NZD", "SEK", "NOK", "DKK", "RUB", "TRY", "IDR", "MYR", "THB", "VND", "PHP", "AED", "SAR",
}

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d-%b-%Y")


def issue(code: str, message: str, severity: str = "error", field: str | None = None) -> dict[str, Any]:
    out = {"code": code, "severity": severity, "message": message}
    if field:
        out["field"] = field
    return out


def map_columns(row: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (mapped fields, unmapped extras)."""
    mapped: dict[str, Any] = {}
    extras: dict[str, Any] = {}
    for key, val in row.items():
        canon = COLUMN_ALIASES.get(str(key).strip().lower().replace(" ", "_"))
        if canon and canon not in mapped:
            mapped[canon] = val.strip() if isinstance(val, str) else val
        else:
            extras[key] = val
    return mapped, extras


def blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def norm_region(v: Any):
    if blank(v):
        return None, None
    s = str(v).strip()
    if s.lower() in REGION_NAMES:
        return REGION_NAMES[s.lower()], None
    up = s.upper()
    if up in KNOWN_REGION_CODES or (2 <= len(up) <= 6 and up.replace("-", "").isalnum()):
        return up, None
    return None, issue("region_unknown", f"Unrecognised region '{s}'", field="region")


def norm_unit(v: Any):
    if blank(v):
        return None, None
    s = str(v).strip().lower()
    if s.startswith("/") or s.startswith("per "):
        s = s.lstrip("/").removeprefix("per ").strip()
    if s == "index" or s.startswith("index,"):
        return "index", None  # price index points (no mass unit)
    if s not in UNIT_KG:
        return None, issue("unit_unknown", f"Unrecognised unit '{v}'", field="unit")
    return UNIT_CANON.get(s, s), None


def convert_price(value: float, from_unit: str, to_unit: str) -> float:
    """Convert a price *per from_unit* into a price *per to_unit*."""
    return value * UNIT_KG[to_unit] / UNIT_KG[from_unit]


def convert_quantity(value: float, from_unit: str, to_unit: str) -> float:
    return value * UNIT_KG[from_unit] / UNIT_KG[to_unit]


def norm_currency(v: Any):
    if blank(v):
        return None, None
    s = str(v).strip().upper()
    if s not in CURRENCIES:
        return None, issue("currency_unknown", f"Unrecognised currency '{v}'", field="currency")
    return s, None


def norm_number(v: Any):
    if blank(v):
        return None, None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v), None
    s = str(v).strip().replace(",", "").replace("$", "")
    try:
        return float(s), None
    except ValueError:
        return None, issue("value_not_numeric", f"Value '{v}' is not a number", field="value")


def norm_datetime(v: Any):
    if blank(v):
        return None, None
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=UTC)).astimezone(UTC), None
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day, tzinfo=UTC), None
    s = str(v).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC), None
    except ValueError:
        pass
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=UTC), None
        except ValueError:
            continue
    return None, issue("date_unparseable", f"Could not parse date '{v}'", field="observed_at")
