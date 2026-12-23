"""M6 / Phase 5: live connectors (recorded fixtures only), second-source check, demand (C19) and trade (C20)."""

from __future__ import annotations

import io
import shutil

import pytest
from conftest import SAMPLES
from sqlalchemy import select

from iaes.data import db
from iaes.data.connectors.base import FIXTURES, DEFAULT_ROUTES, FixtureFetcher
from iaes.data.connectors.runner import run_connector
from iaes.data.models import ClientDeployment, FxRate, Observation

ACTOR = "tester@example.invalid"
FIX = {"mode": "fixtures"}


def _run(api, key, **params):
    r = api.post(f"/connectors/{key}/run", json={**FIX, "params": params})
    assert r.status_code == 200, r.text
    return r.json()


def test_connectors_load_with_provenance_and_licences(api, sample):
    conns = {c["key"]: c for c in api.get("/connectors").json()}
    assert set(conns) == {"boc_fx", "worldbank_pink_sheet", "statcan_wds"}
    assert all(c["licence"] and c["last_run"] is None for c in conns.values())

    fx = _run(api, "boc_fx", start="2026-11-01", end="2026-12-21")
    assert fx["rows_accepted"] == 70 and fx["mode"] == "fixtures"
    assert fx["requests"][0]["url"].startswith("https://www.bankofcanada.ca/valet/observations/FXUSDCAD,FXEURCAD")
    wb = _run(api, "worldbank_pink_sheet")
    assert wb["rows_total"] == 24 and wb["rows_accepted"] == 24
    sc = _run(api, "statcan_wds")
    assert sc["rows_total"] == 60
    assert sc["requests"][0]["method"] == "POST" and sc["requests"][0]["body"][0]["productId"] == 18100258

    # Licence recorded on the Source; last run reported
    conns = {c["key"]: c for c in api.get("/connectors").json()}
    assert "Open Licence" in conns["statcan_wds"]["licence"]
    assert "attribution" in conns["boc_fx"]["licence"] and conns["boc_fx"]["last_run"]["rows_accepted"] == 70
    assert "confirm commercial" in conns["worldbank_pink_sheet"]["licence"]

    s = db.session_factory()()
    try:
        # FX: rate -> ingestion run -> source request
        rate = s.execute(select(FxRate).where(FxRate.base == "USD", FxRate.quote == "CAD")
                         .order_by(FxRate.as_of.desc())).scalars().first()
        assert rate.rate == pytest.approx(1.3, abs=0.2) and rate.source == "Bank of Canada Valet"
        tree = api.get(f"/provenance/fx_rate/{rate.id}").json()
        run_node = tree["derivations"][0]["inputs"][0]
        assert run_node["entity_type"] == "ingestion_run" and run_node["entity_id"] == fx["ingestion_run_id"]
        req = run_node["derivations"][0]["details"]["request"]["requests"][0]
        assert req["url"].startswith("https://www.bankofcanada.ca/valet/") and len(req["sha256"]) == 64

        # World Bank urea: observation -> ingestion run (with request) -> source
        urea = s.execute(select(Observation).where(Observation.commodity_code == "UREA", Observation.region == "INTL")
                         .order_by(Observation.observed_at.desc())).scalars().first()
        assert (urea.value, urea.currency, urea.unit) == (414.4, "USD", "t")
        assert urea.observed_at.date().isoformat() == "2026-11-30"
        tree = api.get(f"/provenance/observation/{urea.id}").json()
        types = {i["entity_type"] for i in tree["derivations"][0]["inputs"]}
        assert types == {"ingestion_run", "source"}
        run_node = next(i for i in tree["derivations"][0]["inputs"] if i["entity_type"] == "ingestion_run")
        details = run_node["derivations"][0]["details"]
        assert "CMO-Historical-Data-Monthly.xlsx" in details["request"]["requests"][0]["url"]
        potash = s.execute(select(Observation).where(Observation.commodity_code == "POTASH",
                                                     Observation.region == "INTL")).scalars().all()
        assert len(potash) == 12 and all(o.status == "accepted" for o in potash)
        # The official spike in the nitrogen price index (SK, quarter to June 2026) trips the outlier check
        q = s.execute(select(Observation).where(Observation.commodity_code == "FIPI_NITROGEN",
                                                Observation.status == "quarantined")).scalars().all()
        assert [(o.region, o.value) for o in q] == [("SK", 168.4)]
    finally:
        s.close()

    # Re-running is a no-op
    again = _run(api, "worldbank_pink_sheet")
    assert again["rows_total"] == 0 and again["rows_skipped_unchanged"] == 24
    fx2 = _run(api, "boc_fx", start="2026-11-01", end="2026-12-21")
    assert fx2["rows_accepted"] == 0


def _wrong_urea_workbook(tmp_path):
    """Copy of the recorded workbook with the latest urea price doubled: a deliberately wrong feed value."""
    from openpyxl import load_workbook

    wb = load_workbook(FIXTURES / "worldbank_cmo_monthly.xlsx")
    ws = wb["Monthly Prices"]
    header = [str(c.value or "").strip() for c in ws[5]]
    col = header.index("Urea") + 1
    last = ws.max_row
    assert ws.cell(last, 1).value == "2026M11"
    ws.cell(last, col).value = ws.cell(last, col).value * 2
    d = tmp_path / "fx"
    d.mkdir()
    for name in set(DEFAULT_ROUTES.values()):
        shutil.copy(FIXTURES / name, d / name)
    wb.save(d / "worldbank_cmo_monthly.xlsx")
    return FixtureFetcher(directory=d)


def test_wrong_feed_value_is_quarantined_and_reviewable(api, sample, tmp_path):
    s = db.session_factory()()
    try:
        run_connector(s, "boc_fx", actor=ACTOR, fetcher=FixtureFetcher(), start="2026-11-01", end="2026-12-21")
        out = run_connector(s, "worldbank_pink_sheet", actor=ACTOR, fetcher=_wrong_urea_workbook(tmp_path))
        s.commit()
        assert out["rows_quarantined"] == 1
        bad = s.execute(select(Observation).where(Observation.status == "quarantined",
                                                  Observation.region == "INTL")).scalar_one()
        assert bad.commodity_code == "UREA" and bad.value == pytest.approx(828.8)
        codes = {i["code"]: i for i in bad.issues}
        assert codes["source_disagreement"]["severity"] == "error"
        cc = bad.cross_check
        assert cc["status"] == "disagrees" and cc["basis"] == "move" and cc["enforced"]
        assert {c["source"] for c in cc["compared_with"]} == {"Sample price file"}
        # The October row (true value) agrees with the provincial prices
        oct_ = s.execute(select(Observation).where(Observation.commodity_code == "UREA", Observation.region == "INTL")
                         .order_by(Observation.observed_at.desc()).offset(1)).scalars().first()
        assert oct_.status == "accepted" and oct_.cross_check["status"] == "agrees"
        bad_id = bad.id
    finally:
        s.close()

    q = api.get("/observations", params={"status": "quarantined"}).json()
    row = next(o for o in q if o["id"] == bad_id)
    assert row["cross_check"]["status"] == "disagrees"
    assert api.post(f"/observations/{bad_id}/review", json={"decision": "accept"}).status_code in (409, 422)
    ok = api.post(f"/observations/{bad_id}/review",
                  json={"decision": "accept", "note": "Checked with the broker: urea did spike"}).json()
    assert ok["status"] == "accepted" and ok["review_note"].startswith("Checked")


def test_single_source_series_are_labelled(api, sample):
    cov = api.get("/cross-check/coverage").json()["series"]
    # Before any connector runs, the sample price file is the only source
    assert cov and all(r["coverage"] == "single-source" for r in cov)
    _run(api, "worldbank_pink_sheet")
    cov = {(r["commodity"], r["region"], r["source"]): r for r in api.get("/cross-check/coverage").json()["series"]}
    assert cov[("UREA", "ON", "Sample price file")]["coverage"] == "multi-source"
    assert cov[("UREA", "INTL", "World Bank Pink Sheet")]["other_sources"] == ["Sample price file"]
    # AMMONIA only comes from the sample file
    assert all(r["coverage"] == "single-source" for k, r in cov.items() if k[0] == "AMMONIA")
    # A new single-source row is labelled, not quarantined
    s = db.session_factory()()
    try:
        rows = s.execute(select(Observation).where(Observation.commodity_code == "AMMONIA")).scalars().all()
        assert all((o.cross_check or {}).get("status", "single_source") == "single_source" for o in rows)
    finally:
        s.close()


def test_landed_cost_uses_c20_duty_and_freight_with_citations(api, sample):
    cid = sample["client_id"]
    _run(api, "boc_fx", start="2026-11-01", end="2026-12-21")
    up = api.post(f"/clients/{cid}/freight-rates",
                  files={"file": ("rates.csv", (SAMPLES / "sample_freight_rates.csv").read_bytes(), "text/csv")})
    assert up.status_code == 201 and up.json()["loaded"] == 7 and not up.json()["errors"]
    tc = api.get(f"/clients/{cid}/trade-check").json()
    hs = {ln["commodity"]: ln["hs"] for ln in tc["lines"]}
    assert hs["UREA"]["status"] == "ok" and hs["UREA"]["tariff_item"] == "3102.10.00"
    assert hs["POTASH"]["tariff_item"] == "3104.20.00"
    duty = {d["origin"]: d for d in tc["lines"][0]["duty"]}
    assert duty["QA"]["rate_pct"] == 0.0 and "MFN Free" in duty["QA"]["basis"]
    lanes = {(ln["origin"], ln["destination"]): ln for ln in tc["lanes"]}
    assert lanes[("US", "Saskatoon DC")]["rate"]["freight_per_t"] == 55.0  # the expired cheaper quote is ignored

    r = api.post(f"/clients/{cid}/landed-cost", json={
        "name": "Urea, C20 inputs", "commodity": "UREA", "destination": "Saskatoon DC",
        "options": [{"origin": "QA", "price": 400, "currency": "USD", "incoterm": "FOB", "label": "Qatar FOB"},
                    {"origin": "BY", "price": 300, "currency": "USD", "incoterm": "FOB", "label": "Belarus FOB"}]})
    assert r.status_code == 201, r.text
    sc = r.json()
    rows = {row["label"]: row for row in sc["rows"]}
    qa = rows["Qatar FOB"]
    assert qa["components"]["duty"] == 0
    assert any("Customs Tariff 3102.10.00" in n for n in qa["inputs"]["notes"])
    assert any("rate sheet" in n for n in qa["inputs"]["notes"])
    assert qa["inputs"]["freight_per_t"] == 46.5 and qa["inputs"]["inland_per_t"] == 52
    assert rows["Belarus FOB"]["inputs"]["duty_pct"] == 35.0  # surtax from the tariff reference's other measures
    inputs = api.get(f"/provenance/landed_cost_scenario/{sc['id']}").json()["derivations"][0]["inputs"]
    types = {i["entity_type"] for i in inputs}
    assert {"freight_rate", "reference", "fx_rate"} <= types
    assert any(i["entity_type"] == "reference" and i["entity_id"].startswith("customs_tariff.json")
               for i in inputs)
    fr = next(i for i in inputs if i["entity_type"] == "freight_rate")
    assert fr["derivations"][0]["inputs"][0]["entity_type"] == "upload"


def test_demand_outlook_for_on_sk_ab(api, sample):
    cid = sample["client_id"]
    _run(api, "statcan_wds")
    up = api.post(f"/clients/{cid}/sales",
                  files={"file": ("sales.csv", (SAMPLES / "sample_sales.csv").read_bytes(), "text/csv")}).json()
    assert up["loaded"] == 207 and not up["errors"]
    out = api.get(f"/clients/{cid}/demand-outlook").json()
    assert out["regions"] == ["ON", "SK", "AB"]
    urea = next(o for o in out["outlooks"] if o["commodity"] == "UREA")
    assert set(urea["regions"]) == {"ON", "SK", "AB"}
    for region, v in urea["regions"].items():
        assert v["direction"] in ("up", "flat", "down") and 0 < v["confidence"] <= 0.9
        assert v["citations"] and {s["signal"] for s in v["signals"]} >= {"official_trend", "client_sales"}
    sk = {s["signal"]: s for s in urea["regions"]["SK"]["signals"]}
    assert sk["client_sales"]["pct"] == pytest.approx(12.0, abs=0.5) and sk["client_sales"]["score"] == 1
    # StatCan N shipments in SK fell 1,323 kt -> 1,217 kt: the signals disagree, so confidence is lower
    assert sk["official_trend"]["series"] == "FERT_N" and sk["official_trend"]["latest"]["value"] == 1217000.0
    assert sk["official_trend"]["score"] == -1 and not urea["regions"]["SK"]["signals_agree"]
    assert urea["regions"]["ON"]["direction"] == "down"  # sales -10% and N shipments -4%
    # Feeds C13
    m = api.get(f"/clients/{cid}/matches", params={"commodity": "UREA"})
    if m.status_code == 200:
        assert m.json()["demand_outlook"].startswith("C19 demand outlook for UREA")
    # Bad rows are reported, not loaded
    bad = api.post(f"/clients/{cid}/sales", files={"file": ("bad.csv", b"sku,commodity,region,period,quantity,unit\n"
                                                    b"X,UREA,ZZ-NOPE,2026-01,10,t\nY,UREA,ON,2026-01,ten,t\n",
                                                    "text/csv")}).json()
    assert bad["loaded"] == 0 and len(bad["errors"]) == 2


def test_remapping_proposes_new_version_with_c19_to_c21(api, sample):
    cid = sample["client_id"]
    # Make the approved deployment look like one approved under the M5 ruleset (no C19-C21)
    s = db.session_factory()()
    try:
        dep = s.get(ClientDeployment, sample["deployment_id"])
        dep.capabilities = [c for c in dep.capabilities if c["id"] not in ("C19", "C20", "C21")]
        dep.ruleset_version = "2026.12-m1.1"
        s.commit()
    finally:
        s.close()
    before = api.get(f"/deployments/{sample['deployment_id']}").json()
    r = api.post(f"/profiles/{sample['profile_id']}/map")
    assert r.status_code == 201
    body = r.json()
    new = body["deployment"]
    assert new["status"] == "proposed" and new["version"] == before["version"] + 1
    assert new["ruleset_version"] == "2026.12-m6.1"
    ch = body["changes"]
    assert ch["ruleset_changed"] and ch["compared_with"]["version"] == before["version"]
    added = {a["id"]: a for a in ch["added"]}
    assert set(added) == {"C19", "C20", "C21"} and all(a["reason"] and a["rule"] for a in added.values())
    caps = {c["id"]: c for c in new["capabilities"]}
    assert caps["C21"]["status"] == "built" and caps["C20"]["config"]["hs_codes"] == {"UREA": "310210",
                                                                                     "POTASH": "310420"}
    # The approved deployment is untouched until someone approves the new version
    after = api.get(f"/deployments/{sample['deployment_id']}").json()
    assert after["status"] == "approved" and after["capabilities"] == before["capabilities"]


def test_demand_and_trade_agents_run_on_mock_model(api, mock_gw, sample):
    cid = sample["client_id"]
    _run(api, "statcan_wds")
    api.post(f"/clients/{cid}/sales",
             files={"file": ("sales.csv", (SAMPLES / "sample_sales.csv").read_bytes(), "text/csv")})
    api.post(f"/clients/{cid}/freight-rates",
             files={"file": ("rates.csv", (SAMPLES / "sample_freight_rates.csv").read_bytes(), "text/csv")})
    agents = {a["name"]: a for a in api.get(f"/clients/{cid}/agents").json()}
    assert agents["demand"]["enabled"] and agents["trade"]["enabled"]
    for name in ("demand", "trade"):
        t = api.post(f"/clients/{cid}/tasks", json={"agent": name}).json()
        task = api.get(f"/tasks/{t['id']}").json()
        assert task["status"] == "needs_review", (name, task.get("last_error"))
        out = task["output"]
        assert out["findings"] and all(f["evidence"] for f in out["findings"])
        assert task["confidence"] > 0.5
    trade = api.get("/tasks", params={"client_id": cid}).json()
    statements = " ".join(f["statement"] for t in trade if t["agent"] == "trade" for f in t["output"]["findings"])
    assert "3102.10.00" in statements and "Freight QA to Port of Vancouver: 46.5 USD/t" in statements


def test_compliance_agent_no_longer_states_duty(api, mock_gw, sample):
    t = api.post(f"/clients/{sample['client_id']}/tasks", json={"agent": "compliance"}).json()
    task = api.get(f"/tasks/{t['id']}").json()
    text = " ".join(f["statement"] for f in task["output"]["findings"])
    assert "tariff" not in text.lower() and "import eligibility" in text


def test_csv_freight_rows_validated(api, sample):
    data = io.BytesIO(b"origin,destination,mode,freight_per_t,currency\nQA,Port of Vancouver,ocean,40,USD\n"
                      b"QAT,Port of Vancouver,ocean,40,USD\nQA,Port of Vancouver,ocean,40,XXX\n")
    r = api.post(f"/clients/{sample['client_id']}/freight-rates", files={"file": ("r.csv", data.read(), "text/csv")})
    assert r.json()["loaded"] == 1 and [e["row"] for e in r.json()["errors"]] == [2, 3]
