"""Landed-cost scenarios (C11): turn options (quotes or what-ifs) into a ranked, traceable cost table."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from iaes.data import audit, provenance
from iaes.data.ingestion.normalise import convert_price
from iaes.data.models import LandedCostScenario, Supplier
from iaes.data.serialise import snapshot
from iaes.procurement import common as C
from iaes.procurement import trade
from iaes.procurement.costing import CostInputs, break_even_price, inputs_dict, landed_cost, sensitivity


@dataclass
class Option:
    """One way of buying: a price from an origin, delivered to a destination."""
    label: str
    price: float
    currency: str
    incoterm: str
    origin: str
    unit: str = "t"
    supplier_id: str | None = None
    quote_id: str | None = None
    freight_per_t: float | None = None  # quoted freight (in the price currency) overrides the lane estimate
    payment_days: int | None = None
    lead_time_days: int | None = None
    flags: list[str] = field(default_factory=list)
    overrides: dict[str, float] = field(default_factory=dict)  # explicit what-if values (target currency)


def build_inputs(session: Session, opt: Option, *, destination: str, currency: str, hs_code: str | None,
                 default_payment_days: int, client_id: str | None = None,
                 ) -> tuple[CostInputs, list[dict[str, Any]], list[str]]:
    """Cost inputs for one option, the provenance refs they came from, and any warnings.

    When the client's deployment enables C20, duty comes from the Canadian customs tariff and freight from the
    client's own quotes/rate sheets (each cited); the illustrative lane table is only a labelled fallback."""
    refs: list[dict[str, Any]] = []
    warnings: list[str] = []
    price = convert_price(opt.price, opt.unit, "t") if opt.unit != "t" else opt.price
    if opt.unit != "t":
        warnings.append(f"Price converted from per {opt.unit} to per t")
    fx, fx_rec = C.fx_rate(session, opt.currency, currency)
    if fx_rec:
        refs.append(provenance.ref("fx_rate", fx_rec.id, f"{fx_rec.base}->{fx_rec.quote} {fx_rec.rate} "
                                                         f"as of {fx_rec.as_of.date().isoformat()}"))
    use_c20 = trade.c20_enabled(session, client_id)
    client_rate = trade.freight_for(session, client_id, opt.origin, destination) if use_c20 and client_id else None
    ln = C.lane(opt.origin, destination)
    if client_rate is not None:
        refs.append(provenance.ref("freight_rate", client_rate.id,
                                   f"C20 client rate ({client_rate.carrier or client_rate.mode}) {opt.origin} -> "
                                   f"{destination}: {client_rate.freight_per_t} {client_rate.currency}/t"))
        base = ln or {"insurance_pct": 0, "port_fees_per_t": 0, "inland_per_t": 0}
        ln = {"freight_per_t": client_rate.freight_per_t, "freight_currency": client_rate.currency,
              "insurance_pct": client_rate.insurance_pct if client_rate.insurance_pct is not None else base["insurance_pct"],
              "port_fees_per_t": client_rate.port_fees_per_t if client_rate.port_fees_per_t is not None
              else base["port_fees_per_t"],
              "inland_per_t": client_rate.inland_per_t if client_rate.inland_per_t is not None else base["inland_per_t"],
              "transit_days": client_rate.transit_days, "mode": client_rate.mode}
    elif ln:
        if use_c20:
            warnings.append(f"C20: no client freight quote for {opt.origin} -> {destination}; using the illustrative "
                            "lane table")
        refs.append(C.ref_link("lanes", f"{opt.origin} -> {destination} ({ln['mode']})"))
    else:
        warnings.append(f"No freight lane {opt.origin} -> {destination}: freight, port and inland costs set to 0")
        ln = {"freight_per_t": 0, "freight_currency": currency, "insurance_pct": 0, "port_fees_per_t": 0,
              "inland_per_t": 0, "transit_days": None, "mode": "unknown"}
    if opt.freight_per_t is not None:
        freight, freight_cur = opt.freight_per_t, opt.currency
    else:
        freight, freight_cur = ln["freight_per_t"], ln["freight_currency"]
    freight_fx, ffx_rec = C.fx_rate(session, freight_cur, currency)
    if ffx_rec and (not fx_rec or ffx_rec.id != fx_rec.id):
        refs.append(provenance.ref("fx_rate", ffx_rec.id, f"{ffx_rec.base}->{ffx_rec.quote} {ffx_rec.rate}"))
    tariff = trade.duty_for(opt.origin, hs_code) if use_c20 else None
    if tariff and tariff["rate_pct"] is not None:
        duty_pct, basis = tariff["rate_pct"], tariff["basis"]
        if tariff["ref"]:
            refs.append(tariff["ref"])
    else:
        if tariff:
            warnings.append(f"C20: {tariff['basis']}; using the illustrative compliance reference")
        duty_pct, basis = C.duty(opt.origin, hs_code)
        refs.append(C.ref_link("compliance", f"tariff {opt.origin} HS {hs_code or 'n/a'}: {duty_pct}% {basis}"))
    defaults = C.reference("lanes")["defaults"]
    notes = []
    if opt.freight_per_t is not None:
        notes.append("Freight as quoted by the supplier")
    elif client_rate is not None:
        notes.append(f"Freight from the client's rate sheet ({client_rate.carrier or client_rate.mode})")
    if tariff and tariff["rate_pct"] is not None:
        notes.append(f"Duty: {basis}")
    i = CostInputs(
        price=price, currency=opt.currency, incoterm=opt.incoterm, fx=fx,
        freight_per_t=opt.overrides.get("freight_per_t", freight), freight_fx=freight_fx,
        insurance_pct=opt.overrides.get("insurance_pct", ln["insurance_pct"]),
        duty_pct=opt.overrides.get("duty_pct", duty_pct),
        port_fees_per_t=opt.overrides.get("port_fees_per_t", ln["port_fees_per_t"]),
        inland_per_t=opt.overrides.get("inland_per_t", ln["inland_per_t"]),
        broker_fee_per_t=defaults["broker_fee_per_t"],
        payment_days=opt.payment_days if opt.payment_days is not None else default_payment_days,
        cost_of_capital_pct=opt.overrides.get("cost_of_capital_pct", defaults["cost_of_capital_pct"]),
        notes=tuple(notes),
    )
    if opt.overrides:
        warnings.append("What-if overrides: " + ", ".join(f"{k}={v}" for k, v in opt.overrides.items()))
    return i, refs, warnings


def payment_days(terms: str | None) -> int:
    """'Net 45' -> 45."""
    if not terms:
        return 0
    digits = "".join(ch if ch.isdigit() else " " for ch in terms).split()
    return int(digits[0]) if digits else 0


def build_scenario(session: Session, *, client_id: str, kind: str, name: str, commodity: str, destination: str,
                   options: list[Option], actor: str, rfq_id: str | None = None,
                   extra_refs: list[dict[str, Any]] | None = None) -> LandedCostScenario:
    dep = C.require_capability(session, client_id, "C11")
    _, data = C.client_profile(session, dep)
    line = C.demand_line(data, commodity)
    currency = C.target_currency(data)
    if line.target_price and line.target_price.currency != currency:
        raise C.ProcurementError("Target price currency differs from the client's reporting currency")
    target = line.target_price.max if line.target_price and line.target_price.max else None
    default_days = payment_days(data.commercial.payment_terms)
    province = C.destination_province(destination)
    bench = C.benchmark(session, commodity, province)
    if bench and bench.currency != currency:
        bench = None
    refs: list[dict[str, Any]] = [provenance.ref("demand_profile", dep.profile_id, f"{commodity} demand line"),
                                  *(extra_refs or [])]
    if bench:
        refs.append(provenance.ref("observation", bench.id, f"benchmark {C.obs_label(bench)}"))

    rows: list[dict[str, Any]] = []
    for opt in options:
        if not opt.incoterm:
            raise C.ProcurementError(f"{opt.label}: Incoterm is required")
        i, orefs, warnings = build_inputs(session, opt, destination=destination, currency=currency,
                                          hs_code=line.hs_code, default_payment_days=default_days,
                                          client_id=client_id)
        for r in orefs:
            if r not in refs:
                refs.append(r)
        if opt.quote_id:
            refs.append(provenance.ref("rfq_quote", opt.quote_id, opt.label))
        result = landed_cost(i)
        flags = list(opt.flags)
        if C.sanctioned(opt.origin):
            flags.append(f"Sanctioned origin {opt.origin}: excluded from ranking")
        row = {
            "label": opt.label, "supplier_id": opt.supplier_id, "quote_id": opt.quote_id, "origin": opt.origin,
            "incoterm": opt.incoterm.upper(), "quoted": {"price": opt.price, "currency": opt.currency, "unit": opt.unit},
            "inputs": inputs_dict(i), "lane": (C.lane(opt.origin, destination) or {}).get("mode"),
            "transit_days": (C.lane(opt.origin, destination) or {}).get("transit_days"),
            "lead_time_days": opt.lead_time_days,
            **result, "warnings": warnings, "flags": flags,
            "eligible": not any("excluded from ranking" in f for f in flags),
            "sensitivity": sensitivity(i),
            "vs_target": round(result["total"] - target, 2) if target else None,
            "vs_benchmark_pct": round((result["total"] - bench.value) / bench.value * 100, 2) if bench else None,
            "break_even_price": break_even_price(i, target) if target else None,
        }
        rows.append(row)

    eligible = sorted((r for r in rows if r["eligible"]), key=lambda r: r["total"])
    for n, r in enumerate(eligible, start=1):
        r["rank"] = n
    for r in rows:
        r.setdefault("rank", None)
        r["explanation"] = _explain(r, eligible, target, currency, bench)
    rows.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0))
    best = eligible[0] if eligible else None
    summary = {
        "best": best["label"] if best else None,
        "best_total": best["total"] if best else None,
        "spread": round(eligible[-1]["total"] - eligible[0]["total"], 2) if len(eligible) > 1 else 0.0,
        "target": target, "benchmark": bench.value if bench else None,
        "benchmark_label": C.obs_label(bench) if bench else None,
        "benchmark_observation_id": bench.id if bench else None,
        "options": len(rows), "eligible": len(eligible),
        "top_driver": best["sensitivity"][0]["label"] if best else None,
        "annual_volume": line.annual_volume,
        "annual_saving_vs_target": round((target - best["total"]) * line.annual_volume, 0)
        if best and target and line.annual_volume else None,
    }
    sc = LandedCostScenario(client_id=client_id, kind=kind, rfq_id=rfq_id, name=name, commodity_code=commodity,
                            destination=destination, currency=currency, rows=rows, summary=summary,
                            assumptions={"lanes": C.ref_id("lanes"), "tariffs": C.ref_id("compliance"),
                                         "payment_terms": data.commercial.payment_terms,
                                         "cost_of_capital_pct": C.reference("lanes")["defaults"]["cost_of_capital_pct"],
                                         "duty_basis": "value for duty = goods value on FOB basis"},
                            created_by=actor)
    session.add(sc)
    session.flush()
    provenance.record(session, entity_type="landed_cost_scenario", entity_id=sc.id, derived_from=refs,
                      transform=f"procurement.landed_cost.{kind}", transform_version="1.0",
                      details={"rows": len(rows), "currency": currency})
    audit.record(session, actor=actor, action="landed_cost.created", entity_type="landed_cost_scenario",
                 entity_id=sc.id, after={k: v for k, v in snapshot(sc).items() if k != "rows"})
    return sc


def _explain(r: dict[str, Any], eligible: list[dict[str, Any]], target: float | None, cur: str, bench) -> str:  # noqa: ANN001
    if not r["eligible"]:
        return "Not ranked: " + "; ".join(f for f in r["flags"] if "excluded" in f)
    parts = []
    c = r["components"]
    if r["rank"] == 1:
        nxt = eligible[1]["total"] - r["total"] if len(eligible) > 1 else None
        parts.append("Lowest landed cost" + (f", {nxt:.2f} {cur}/t below the next option" if nxt is not None else ""))
    else:
        parts.append(f"{r['total'] - eligible[0]['total']:.2f} {cur}/t above the best option")
    biggest = max(((k, v) for k, v in c.items() if k != "goods"), key=lambda kv: kv[1], default=None)
    if biggest and biggest[1] > 0.01 * r["total"]:
        parts.append(f"largest cost after the goods is {biggest[0].replace('_', ' ')} ({biggest[1]:.2f})")
    if target is not None:
        parts.append(f"{'under' if r['total'] <= target else 'over'} target by {abs(r['total'] - target):.2f}")
    if bench is not None and r["vs_benchmark_pct"] is not None:
        parts.append(f"{r['vs_benchmark_pct']:+.1f}% vs the {bench.region} market price")
    parts.append(f"most sensitive to {r['sensitivity'][0]['label'].lower()} (swing {r['sensitivity'][0]['swing']:.2f})")
    return "; ".join(parts) + "."


def custom_scenario(session: Session, *, client_id: str, name: str, commodity: str, destination: str,
                    options: list[dict[str, Any]], actor: str) -> LandedCostScenario:
    opts = []
    for o in options:
        sup = session.get(Supplier, o["supplier_id"]) if o.get("supplier_id") else None
        opts.append(Option(label=o.get("label") or (sup.legal_name if sup else f"{o['origin']} {o['incoterm']}"),
                           price=float(o["price"]), currency=o["currency"].upper(), incoterm=o["incoterm"].upper(),
                           origin=(o.get("origin") or (sup.country if sup else "")).upper(), unit=o.get("unit", "t"),
                           supplier_id=sup.id if sup else None, payment_days=o.get("payment_days"),
                           freight_per_t=o.get("freight_per_t"), overrides=o.get("overrides") or {}))
    refs = [provenance.ref("supplier", o.supplier_id) for o in opts if o.supplier_id]
    return build_scenario(session, client_id=client_id, kind="custom", name=name, commodity=commodity,
                          destination=destination, options=opts, actor=actor, extra_refs=refs)
