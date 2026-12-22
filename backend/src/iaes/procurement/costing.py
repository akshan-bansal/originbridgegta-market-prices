"""Landed-cost maths. Pure functions: no database, so every figure is reproducible from its inputs.

All amounts are per tonne in the target currency unless stated otherwise.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

# What the seller's price already covers, by Incoterm (2020).
INCLUDES_FREIGHT = {"CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"}
INCLUDES_INSURANCE = {"CIF", "CIP", "DAP", "DPU", "DDP"}
DELIVERED = {"DAP", "DPU", "DDP"}  # delivered to the named place: port and inland costs are the seller's
INCLUDES_DUTY = {"DDP"}
INCOTERMS = {"EXW", "FCA", "FAS", "FOB", *INCLUDES_FREIGHT}


@dataclass(frozen=True)
class CostInputs:
    price: float                 # seller's price per tonne, in `currency`
    currency: str
    incoterm: str
    fx: float                    # 1 unit of `currency` in the target currency
    freight_per_t: float = 0.0   # main carriage per tonne, in `freight_currency`
    freight_fx: float = 1.0      # 1 unit of freight currency in the target currency
    insurance_pct: float = 0.0   # % of (goods + freight)
    duty_pct: float = 0.0        # % of the value for duty (goods value, FOB basis)
    port_fees_per_t: float = 0.0
    inland_per_t: float = 0.0
    broker_fee_per_t: float = 0.0
    payment_days: int = 0
    cost_of_capital_pct: float = 0.0
    notes: tuple[str, ...] = field(default_factory=tuple)


def landed_cost(i: CostInputs) -> dict[str, Any]:
    """Break a quote down into what it really costs delivered, per tonne, in the target currency."""
    term = i.incoterm.upper()
    if term not in INCOTERMS:
        raise ValueError(f"Unknown Incoterm '{i.incoterm}'")
    price_t = i.price * i.fx
    freight_est = i.freight_per_t * i.freight_fx
    goods_value = price_t
    notes = list(i.notes)
    # Value for duty is the goods value without international freight and insurance (FOB basis).
    if term in INCLUDES_FREIGHT:
        goods_value -= freight_est
        notes.append(f"Freight included in {term} price; {freight_est:.2f}/t lane estimate removed for value for duty")
    insurance_est = i.insurance_pct / 100 * (goods_value + freight_est)
    if term in INCLUDES_INSURANCE:
        goods_value -= insurance_est
    goods_value = max(goods_value, 0.0)
    freight = 0.0 if term in INCLUDES_FREIGHT else freight_est
    insurance = 0.0 if term in INCLUDES_INSURANCE else insurance_est
    duty = 0.0 if term in INCLUDES_DUTY else i.duty_pct / 100 * goods_value
    port = 0.0 if term in DELIVERED else i.port_fees_per_t
    inland = 0.0 if term in DELIVERED else i.inland_per_t
    broker = 0.0 if term in INCLUDES_DUTY else i.broker_fee_per_t
    # Paying later is worth something: the credit is the cost of capital over the payment period.
    financing = -price_t * i.cost_of_capital_pct / 100 * i.payment_days / 365
    components = {"goods": price_t, "freight": freight, "insurance": insurance, "duty": duty,
                  "port_fees": port, "inland": inland, "broker": broker, "payment_terms_credit": financing}
    total = sum(components.values())
    return {"components": {k: round(v, 2) for k, v in components.items()}, "total": round(total, 2),
            "value_for_duty": round(goods_value, 2), "notes": notes}


# Sensitivity drivers: (label, how to make the low and the high case).
DRIVERS: dict[str, tuple[str, Any]] = {
    "price": ("Supplier price ±10%", lambda i, s: replace(i, price=i.price * (1 + 0.10 * s))),
    "fx": ("FX rate ±5%", lambda i, s: replace(i, fx=i.fx * (1 + 0.05 * s), freight_fx=i.freight_fx * (1 + 0.05 * s))),
    "freight": ("Freight ±20%", lambda i, s: replace(i, freight_per_t=i.freight_per_t * (1 + 0.20 * s))),
    "insurance": ("Insurance rate ±50%", lambda i, s: replace(i, insurance_pct=i.insurance_pct * (1 + 0.50 * s))),
    "duty": ("Tariff 0 / +10 pts", lambda i, s: replace(i, duty_pct=0.0 if s < 0 else i.duty_pct + 10)),
    "inland": ("Inland and port ±25%", lambda i, s: replace(i, inland_per_t=i.inland_per_t * (1 + 0.25 * s),
                                                           port_fees_per_t=i.port_fees_per_t * (1 + 0.25 * s))),
}


def sensitivity(i: CostInputs) -> list[dict[str, Any]]:
    """One-at-a-time sensitivity (tornado): each driver's low and high total, sorted by swing."""
    base = landed_cost(i)["total"]
    out = []
    for key, (label, make) in DRIVERS.items():
        low, high = landed_cost(make(i, -1))["total"], landed_cost(make(i, 1))["total"]
        out.append({"driver": key, "label": label, "low": low, "high": high,
                    "swing": round(abs(high - low), 2), "low_delta": round(low - base, 2),
                    "high_delta": round(high - base, 2)})
    return sorted(out, key=lambda d: -d["swing"])


def break_even_price(i: CostInputs, target_total: float) -> float | None:
    """Seller price (in the quote currency) at which the landed total equals the target. Linear in price."""
    t0 = landed_cost(replace(i, price=0.0))["total"]
    t1 = landed_cost(replace(i, price=10000.0))["total"]
    slope = (t1 - t0) / 10000.0  # wide step so rounding of the totals doesn't distort the slope
    if slope <= 0:
        return None
    return round((target_total - t0) / slope, 2)


def inputs_dict(i: CostInputs) -> dict[str, Any]:
    d = asdict(i)
    d["notes"] = list(i.notes)
    return d
