from conftest import SAMPLES, days_ago


def test_actor_header_required(api):
    r = api.post("/clients", json={"name": "X"}, headers={"X-Actor": ""})
    assert r.status_code == 401


def test_full_client_lifecycle_and_data_flow(api, sample_profile):
    # 1-2. intake -> draft profile
    client = api.post("/clients", json={"name": "placeholder"}).json()
    draft = dict(sample_profile, goals=[])
    prof = api.post(f"/clients/{client['id']}/profiles", json={"data": draft}).json()
    assert prof["version"] == 1 and prof["status"] == "draft"
    assert api.get(f"/profiles/{prof['id']}/gaps").json()["blocking"] == 1
    r = api.post(f"/profiles/{prof['id']}/confirm")
    assert r.status_code == 409 and "goals" in r.json()["detail"]
    assert api.post(f"/profiles/{prof['id']}/map").status_code == 409  # not confirmed

    # second version with extracted low-confidence field, then confirm that field
    prof2 = api.post(f"/clients/{client['id']}/profiles", json={
        "data": sample_profile,
        "field_provenance": {"demand_lines[0].annual_volume": {"source": "document:rfp.pdf#p3", "confidence": 0.6}},
    }).json()
    assert prof2["version"] == 2
    assert api.post(f"/profiles/{prof2['id']}/confirm").status_code == 409
    api.post(f"/profiles/{prof2['id']}/fields/confirm", json={"path": "demand_lines[0].annual_volume"})
    assert api.post(f"/profiles/{prof2['id']}/confirm").json()["status"] == "confirmed"
    assert api.get(f"/clients/{client['id']}").json()["name"] == "Prairie Grow Supply (sample)"

    # 3. map -> proposed deployment
    out = api.post(f"/profiles/{prof2['id']}/map").json()
    dep = out["deployment"]
    assert dep["status"] == "proposed" and len(dep["capabilities"]) == 19
    assert api.post(f"/deployments/{dep['id']}/decision", json={"decision": "reject"}).status_code == 409

    # 4. approve -> provisioning creates the commodity registry
    dec = api.post(f"/deployments/{dep['id']}/decision", json={"decision": "approve"}).json()
    assert {p["code"] for p in dec["provisioned"] if p["type"] == "commodity"} == {"UREA", "POTASH"}
    assert sum(p["type"] == "monitor_rule" for p in dec["provisioned"]) == 12  # C12: 2 commodities x 3 provinces x 2 kinds
    assert {c["code"] for c in api.get("/commodities").json()} == {"UREA", "POTASH"}
    dep_prov = api.get(f"/provenance/client_deployment/{dep['id']}").json()
    assert dep_prov["derivations"][0]["inputs"][0]["entity_id"] == prof2["id"]

    # data: upload the sample CSV
    src = api.post("/sources", json={"name": "Sample prices", "kind": "file", "reliability_tier": "B"}).json()
    run = api.post("/ingest/file", data={"source_id": src["id"]},
                   files={"file": ("prices_sample.csv", (SAMPLES / "prices_sample.csv").read_bytes(), "text/csv")}).json()
    assert run["rows_total"] == 82
    quarantined = api.get("/quarantine").json()
    assert len(quarantined) == run["rows_quarantined"] >= 8

    # review: accept an overridable issue with a note
    future = next(o for o in quarantined if any(i["code"] == "date_in_future" for i in o["issues"]))
    reviewed = api.post(f"/observations/{future['id']}/review",
                        json={"decision": "accept", "note": "Forward contract price, confirmed"}).json()
    assert reviewed["status"] == "accepted"

    # every accepted number traces back to its source
    obs = api.get("/observations", params={"commodity": "UREA", "region": "ON"}).json()
    assert obs and all(o["status"] == "accepted" for o in obs)
    tree = api.get(f"/provenance/observation/{obs[0]['id']}").json()
    assert {i["entity_type"] for i in tree["derivations"][0]["inputs"]} == {"ingestion_run", "source"}

    # manual entry + audit trail
    api.post("/ingest/manual", json={"source_id": src["id"], "record": {
        "commodity": "POTASH", "region": "AB", "price": 520, "currency": "CAD", "date": days_ago(0)}})
    actions = {a["action"] for a in api.get("/audit", params={"limit": 500}).json()}
    assert {"client.created", "profile.confirmed", "deployment.proposed", "deployment.approved",
            "commodity.provisioned", "ingestion.completed", "observation.review.accept"} <= actions
    assert api.get("/audit/verify").json()["ok"] is True


def test_registry_and_404s(api):
    c = api.post("/commodities", json={"code": "wheat", "name": "Wheat", "unit": "tonnes"}).json()
    assert c["code"] == "WHEAT" and c["unit"] == "t"
    assert api.post("/commodities", json={"code": "WHEAT", "name": "dup"}).status_code == 409
    assert api.post("/commodities", json={"code": "X", "name": "x", "unit": "bushel"}).status_code == 422
    assert api.patch(f"/commodities/{c['id']}", json={"hs_code": "1001"}).json()["hs_code"] == "1001"
    s = api.post("/suppliers", json={"legal_name": "Acme", "country": "us", "commodity_codes": ["wheat"]}).json()
    assert api.get("/suppliers", params={"commodity": "WHEAT"}).json()[0]["id"] == s["id"]
    assert api.get("/clients/nope").status_code == 404
    assert api.get("/provenance/observation/nope").status_code == 404
    assert len(api.get("/capabilities").json()) == 21
    assert api.get("/rules").json()["ruleset_version"]
    assert api.get("/health").json()["status"] == "ok"
