"""Source adapters. Each returns raw records (dicts of strings/values) for the pipeline.

Adapters do no validation: they only turn an input into rows so that every
row, good or bad, reaches the validator and is kept.
"""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class AdapterResult:
    adapter: str
    input_ref: str | None
    sha256: str | None
    rows: list[dict[str, Any]]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def from_csv(data: bytes, filename: str | None = None) -> AdapterResult:
    text = data.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    rows = [{(k or "").strip(): v for k, v in row.items() if k is not None} for row in reader]
    return AdapterResult("csv", filename, _sha(data), rows)


def from_excel(data: bytes, filename: str | None = None, sheet: str | None = None) -> AdapterResult:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    header = next(it, None)
    rows: list[dict[str, Any]] = []
    if header:
        keys = [str(h).strip() if h is not None else "" for h in header]
        for values in it:
            if values is None or all(v is None or v == "" for v in values):
                continue
            rows.append({k: v for k, v in zip(keys, values, strict=False) if k})
    return AdapterResult("excel", filename, _sha(data), rows)


def from_file(data: bytes, filename: str) -> AdapterResult:
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        return from_excel(data, filename)
    if name.endswith(".csv") or name.endswith(".txt"):
        return from_csv(data, filename)
    raise ValueError(f"Unsupported file type: {filename} (use .csv or .xlsx)")


def from_records(records: list[dict[str, Any]], ref: str | None = None, adapter: str = "records") -> AdapterResult:
    import json

    digest = _sha(json.dumps(records, sort_keys=True, default=str).encode())
    return AdapterResult(adapter, ref, digest, [dict(r) for r in records])


def from_rest(url: str, records_key: str | None = None, timeout: float = 30.0,
              client: httpx.Client | None = None) -> AdapterResult:
    """Fetch a JSON endpoint that returns a list of records (or an object holding one under `records_key`)."""
    owns = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        resp = client.get(url)
        resp.raise_for_status()
        payload = resp.json()
    finally:
        if owns:
            client.close()
    records = payload[records_key] if records_key else payload
    if not isinstance(records, list):
        raise ValueError("REST source must return a list of records")
    res = from_records(records, ref=url, adapter="rest")
    return res
