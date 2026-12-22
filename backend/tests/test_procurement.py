"""Phase 3: dossiers, RFQs, landed cost, monitoring, matching."""

from __future__ import annotations

from dataclasses import replace

import pytest

from iaes.procurement.costing import CostInputs, break_even_price, landed_cost, sensitivity


def test_landed_cost_by_incoterm():
    base = CostInputs(price=400, currency="USD", incoterm="FCA", fx=1.37, freight_per_t=50, freight_fx=1.37,
                      insurance_pct=0.3, duty_pct=6.5, port_fees_per_t=10, inland_per_t=20, broker_fee_per_t=1.5)
    fca = landed_cost(base)
    c = fca["components"]
    assert c["goods"] == 548.0 and c["freight"] == 68.5
    assert c["duty"] == round(548.0 * 0.065, 2)  # duty on goods value only (FOB basis)
    assert fca["total"] == round(sum(c.values()), 2)
    # CIF: same goods value if price = FCA + freight + insurance, so the delivered cost is (almost) the same
    cif_price = 400 + 50 + (0.003 * (548 + 68.5)) / 1.37
    cif = landed_cost(replace(base, price=cif_price, incoterm="CIF"))
    assert cif["components"]["freight"] == 0 and cif["components"]["insurance"] == 0
    assert abs(cif["total"] - fca["total"]) < 0.05
    assert abs(cif["value_for_duty"] - fca["value_for_duty"]) < 0.05
    # DDP: nothing on top but nothing of ours either
    ddp = landed_cost(replace(base, incoterm="DDP", price=600))
    assert ddp["total"] == round(600 * 1.37, 2)
    with pytest.raises(ValueError):
        landed_cost(replace(base, incoterm="XYZ"))


def test_payment_terms_credit_and_sensitivity_and_break_even():
    i = CostInputs(price=400, currency="USD", incoterm="FCA", fx=1.37, freight_per_t=50, freight_fx=1.37,
                   payment_days=60, cost_of_capital_pct=7)
    assert landed_cost(i)["components"]["payment_terms_credit"] == round(-548 * 0.07 * 60 / 365, 2)
    sens = sensitivity(i)
    assert sens[0]["driver"] == "price" and sens[0]["swing"] > sens[-1]["swing"]
    assert all(s["low"] <= landed_cost(i)["total"] <= s["high"] or s["swing"] == 0 for s in sens)
    be = break_even_price(i, 650.0)
    assert abs(landed_cost(replace(i, price=be))["total"] - 650.0) < 0.02


@pytest.fixture()
def demo(engine, sample):
    from iaes.data import db
    from iaes.procurement.fixtures import load_demo

    s = db.session_factory()()
    out = load_demo(s, sample["client_id"], "fixture@example.invalid")
    ids = {"rfq": out["rfq"].id, "comparison": out["comparison"].id,
           "dossiers": {d.content["supplier"]["legal_name"]: d.id for d in out["dossiers"]},
           "events": [e.id for e in out["events"]]}
    s.commit()
    s.close()
    return {**sample, **ids}


def test_sample_client_gets_dossier_rfq_comparison_and_landed_cost_traceable(api, demo):
    """SCOPE Phase 3 done-when: a dossier, an RFQ comparison and a landed-cost table, each traceable to inputs."""
    cid = demo["client_id"]
    # Dossier
    d = api.get(f"/dossiers/{demo['dossiers']['Northgate Nitrogen LLC (sample)']}").json()
    assert d["recommendation"] == "ready"
    assert d["content"]["quotes"] and d["content"]["market_benchmarks"] and d["content"]["logistics"]
    bad = api.get(f"/dossiers/{demo['dossiers']['Eastern Bloc Minerals (sample)']}").json()
    assert bad["recommendation"] == "do_not_source" and bad["content"]["risk"]["level"] == "high"
    tree = api.get(f"/provenance/supplier_dossier/{d['id']}").json()
    types = {i["entity_type"] for i in tree["derivations"][0]["inputs"]}
    assert {"supplier", "demand_profile", "reference", "rfq_quote", "observation"} <= types

    # RFQ: drafted, not sent; sanctioned supplier not invited
    rfq = api.get(f"/rfqs/{demo['rfq']}").json()
    assert rfq["status"] == "draft" and "DRAFT: not sent" in rfq["document"]
    assert rfq["quantity"] == 5000 and rfq["destination"] == "Saskatoon DC"
    assert "Eastern Bloc Minerals (sample)" not in rfq["suppliers"].values()
    assert len(rfq["quotes"]) == 3 and rfq["comparisons"] == [demo["comparison"]]

    # Comparison = landed-cost table, ranked, every row with breakdown and sensitivity
    sc = api.get(f"/landed-cost/{demo['comparison']}").json()
    assert sc["kind"] == "rfq_comparison" and sc["currency"] == "CAD"
    ranks = [r["rank"] for r in sc["rows"]]
    assert ranks == [1, 2, 3]
    totals = [r["total"] for r in sc["rows"]]
    assert totals == sorted(totals)
    best = sc["rows"][0]
    assert best["label"] == "Gulf Granular Trading (sample)" and best["incoterm"] == "CFR"
    assert any("Partial quantity" in f for f in best["flags"])
    assert best["components"]["freight"] == 0 and best["components"]["inland"] > 0  # CFR Vancouver, rail inland
    assert best["sensitivity"][0]["driver"] == "price" and best["explanation"].startswith("Lowest landed cost")
    assert sc["summary"]["target"] == 620 and sc["summary"]["benchmark"] is not None
    tree = api.get(f"/provenance/landed_cost_scenario/{sc['id']}").json()
    inputs = tree["derivations"][0]["inputs"]
    types = {i["entity_type"] for i in inputs}
    assert {"rfq", "rfq_quote", "fx_rate", "reference", "observation", "demand_profile"} <= types
    quote_node = next(i for i in inputs if i["entity_type"] == "rfq_quote")
    assert {i["entity_type"] for i in quote_node["derivations"][0]["inputs"]} >= {"rfq", "supplier", "source"}
    fx_node = next(i for i in inputs if i["entity_type"] == "fx_rate")
    assert fx_node["derivations"][0]["inputs"][0]["entity_type"] == "reference"
    audit = api.get("/audit", params={"entity_type": "rfq", "entity_id": demo["rfq"]}).json()
    assert [a["action"] for a in audit] == ["rfq.drafted"]


def test_custom_scenario_what_if_and_sanctioned_origin(api, demo):
    cid = demo["client_id"]
    r = api.post(f"/clients/{cid}/landed-cost", json={
        "name": "Potash options", "commodity": "POTASH", "destination": "Saskatoon DC",
        "options": [
            {"origin": "CA", "price": 470, "currency": "CAD", "incoterm": "FCA", "label": "Domestic"},
            {"origin": "CA", "price": 470, "currency": "CAD", "incoterm": "FCA", "label": "Domestic, freight +50%",
             "overrides": {"freight_per_t": 27}},
            {"origin": "BY", "price": 300, "currency": "USD", "incoterm": "FOB", "label": "Sanctioned"},
        ]})
    assert r.status_code == 201, r.text
    rows = {row["label"]: row for row in r.json()["rows"]}
    assert rows["Sanctioned"]["rank"] is None and not rows["Sanctioned"]["eligible"]
    assert rows["Sanctioned"]["components"]["duty"] > 0  # 35% surtax in the reference
    assert rows["Domestic"]["rank"] == 1
    assert rows["Domestic, freight +50%"]["total"] - rows["Domestic"]["total"] == pytest.approx(9.0, abs=0.01)
    assert any("What-if" in w for w in rows["Domestic, freight +50%"]["warnings"])
    assert api.post(f"/clients/{cid}/landed-cost", json={
        "name": "x", "commodity": "SULPHUR", "destination": "Saskatoon DC",
        "options": [{"origin": "CA", "price": 1, "currency": "CAD", "incoterm": "FCA"}]}).status_code == 409
    assert api.post(f"/clients/{cid}/landed-cost", json={
        "name": "x", "commodity": "UREA", "destination": "Saskatoon DC",
        "options": [{"origin": "CA", "price": 1, "currency": "JPY", "incoterm": "FCA"}]}).status_code == 409  # no FX


def test_rfq_validation_and_quotes(api, demo):
    cid = demo["client_id"]
    sups = {s["legal_name"]: s["id"] for s in api.get("/suppliers").json()}
    r = api.post(f"/clients/{cid}/rfqs", json={"commodity": "POTASH",
                                              "supplier_ids": [sups["Eastern Bloc Minerals (sample)"]]})
    assert r.status_code == 409 and "sanctions" in r.json()["detail"]
    r = api.post(f"/clients/{cid}/rfqs", json={"commodity": "POTASH", "incoterms": ["XYZ"]})
    assert r.status_code == 409
    r = api.post(f"/clients/{cid}/rfqs", json={"commodity": "POTASH", "destination": "Hamilton DC"})
    assert r.status_code == 201
    rfq = r.json()
    assert rfq["quantity"] == 8750 and rfq["invited_supplier_ids"] == [sups["Prairie Potash Co-op (sample)"]]
    assert api.post(f"/rfqs/{rfq['id']}/comparison").status_code == 409  # no quotes yet
    q = api.post(f"/rfqs/{rfq['id']}/quotes", json={"supplier_id": sups["Prairie Potash Co-op (sample)"],
                                                    "price": 21.5, "currency": "CAD", "unit": "st", "incoterm": "FCA",
                                                    "source": "Phone call 2026-12-20"})
    assert q.status_code == 201, q.text
    sc = api.post(f"/rfqs/{rfq['id']}/comparison").json()
    row = sc["rows"][0]
    assert row["inputs"]["price"] == pytest.approx(21.5 / 0.90718474, rel=1e-6)  # per short ton -> per tonne
    assert "converted" in row["warnings"][0]
    assert api.post(f"/rfqs/{rfq['id']}/quotes", json={"supplier_id": sups["Prairie Potash Co-op (sample)"],
                                                       "price": 1, "currency": "CAD", "incoterm": "ABC",
                                                       "source": "x"}).status_code == 409


def test_monitoring_rules_events_and_decisions(api, demo):
    cid = demo["client_id"]
    rules = api.get(f"/clients/{cid}/monitor-rules").json()
    # 2 commodities x 3 provinces x (pct_move + above target), provisioned when the deployment was approved
    assert len(rules) == 12 and {r["origin"] for r in rules} == {f"deployment:{demo['deployment_id']}"}
    events = api.get(f"/clients/{cid}/monitor-events").json()
    assert len(events) == len(demo["events"]) >= 1
    assert any("above the target of 620" in e["message"] for e in events)
    assert api.post(f"/clients/{cid}/monitors/evaluate").json() == []  # idempotent
    # Lower a % threshold so a move fires, with the baseline cited
    rule = next(r for r in rules if r["kind"] == "pct_move" and r["commodity_code"] == "UREA" and r["region"] == "SK")
    api.patch(f"/monitor-rules/{rule['id']}", json={"threshold": 1})
    new = api.post(f"/clients/{cid}/monitors/evaluate").json()
    assert len(new) == 1 and new[0]["baseline_observation_id"] and new[0]["change_pct"] >= 1
    tree = api.get(f"/provenance/monitor_event/{new[0]['id']}").json()
    assert [i["entity_type"] for i in tree["derivations"][0]["inputs"]] == ["monitor_rule", "observation", "observation"]
    ev = new[0]["id"]
    assert api.post(f"/monitor-events/{ev}/decision", json={"decision": "dismiss"}).status_code == 409
    assert api.post(f"/monitor-events/{ev}/decision", json={"decision": "acknowledge"}).json()["status"] == "acknowledged"
    assert api.post(f"/monitor-events/{ev}/decision", json={"decision": "dismiss", "note": "x"}).status_code == 409


def test_capability_gates_and_matching(api, demo, sample_profile):
    cid = demo["client_id"]
    # C13 is not in the sample deployment (buyer, goal reduce_cost)
    assert api.get(f"/clients/{cid}/matches", params={"commodity": "UREA"}).status_code == 409
    # A buyer with a diversify goal gets C13
    prof = dict(sample_profile, goals=["reduce_cost", "diversify_supply"],
                company={**sample_profile["company"], "name": "Diversifier (sample)"})
    c2 = api.post("/clients", json={"name": "Diversifier (sample)"}).json()["id"]
    p2 = api.post(f"/clients/{c2}/profiles", json={"data": prof}).json()["id"]
    api.post(f"/profiles/{p2}/confirm")
    dep = api.post(f"/profiles/{p2}/map").json()["deployment"]
    assert api.post(f"/deployments/{dep['id']}/decision", json={"decision": "approve"}).status_code == 200
    m = api.get(f"/clients/{c2}/matches", params={"commodity": "POTASH"}).json()
    assert m["side"] == "find_suppliers"
    by = {x["name"]: x for x in m["matches"]}
    assert by["Prairie Potash Co-op (sample)"]["rank"] == 1 and by["Prairie Potash Co-op (sample)"]["reasons"]
    assert by["Eastern Bloc Minerals (sample)"]["rank"] is None and "sanctions" in by["Eastern Bloc Minerals (sample)"]["excluded"]
    # Without an approved deployment nothing runs
    c3 = api.post("/clients", json={"name": "No deployment"}).json()["id"]
    assert api.post(f"/clients/{c3}/rfqs", json={"commodity": "UREA"}).status_code == 409
    assert api.get("/clients/nope/matches", params={"commodity": "UREA"}).status_code == 404


def test_seller_side_matches_reference_buyers(engine, sample_profile):
    from iaes.procurement.matching import score_buyers
    from iaes.mapping.profile import DemandProfileData

    data = DemandProfileData.model_validate(dict(sample_profile, company={**sample_profile["company"], "role": "seller"}))
    out = score_buyers(data, "POTASH")
    assert [b["name"] for b in out if b["rank"]] and all(b["reasons"] for b in out)


def test_fx_put_and_inverse(api, demo):
    r = api.put("/fx", json={"base": "CAD", "quote": "USD", "rate": 0.70, "as_of": "2026-12-15T00:00:00Z",
                             "source": "Treasury desk (sample)"})
    assert r.status_code == 200
    assert api.put("/fx", json={"base": "CAD", "quote": "USD", "rate": -1, "as_of": "2026-12-15T00:00:00Z",
                                "source": "x"}).status_code == 422
    from iaes.data import db
    from iaes.procurement.common import fx_rate

    s = db.session_factory()()
    rate, rec = fx_rate(s, "USD", "CAD")
    assert rate == pytest.approx(1 / 0.70) and rec.base == "CAD"  # newer inverse wins
    s.close()
