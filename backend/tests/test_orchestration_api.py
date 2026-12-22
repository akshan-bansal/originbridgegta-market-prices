"""M3 API: agents from the API, document intake pre-fills the profile, LLM mapping review, usage and budgets."""

from conftest import SAMPLES


def test_run_agent_from_api_then_approve(api, mock_gw, sample):
    cid = sample["client_id"]
    agents = {a["name"]: a for a in api.get(f"/clients/{cid}/agents").json()}
    assert agents["market"]["enabled"] and agents["compliance"]["enabled"]
    r = api.post(f"/clients/{cid}/tasks", json={"agent": "market", "input": {"commodity": "UREA"}},
                 headers={"Idempotency-Key": "run-1"})
    assert r.status_code == 201
    task = api.get(f"/tasks/{r.json()['id']}").json()  # background task already ran under TestClient
    assert task["status"] == "needs_review" and task["confidence"] > 0.7
    assert task["model_calls"] and all(c["cost_usd"] > 0 for c in task["model_calls"])
    again = api.post(f"/clients/{cid}/tasks", json={"agent": "market", "input": {"commodity": "UREA"}},
                     headers={"Idempotency-Key": "run-1"})
    assert again.json()["id"] == task["id"]
    assert api.post(f"/tasks/{task['id']}/decision", json={"decision": "reject"}).status_code == 409
    ok = api.post(f"/tasks/{task['id']}/decision", json={"decision": "approve", "note": "fine"}).json()
    assert ok["status"] == "approved"
    tree = api.get(f"/provenance/agent_task/{task['id']}").json()
    assert tree["derivations"][0]["model"] == "claude-opus-5-5"
    assert {t["status"] for t in api.get("/tasks", params={"client_id": cid}).json()} == {"approved"}
    assert api.post(f"/clients/{cid}/tasks", json={"agent": "bogus"}).status_code == 409


def test_document_intake_prefills_profile_for_confirmation(api, mock_gw, engine):
    doc = (SAMPLES / "sample_rfp.md").read_bytes()
    r = api.post("/intake/document", files={"file": ("sample_rfp.md", doc, "text/markdown")})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "needs_review" and task["agent"] == "intake"
    prof = api.get(f"/profiles/{task['output']['profile_id']}").json()
    assert prof["status"] == "draft" and prof["data"]["company"]["name"] == "Prairie Grow Supply (sample)"
    calls = api.get("/model-calls", params={"task_id": task["id"]}).json()
    assert calls and all(c["client_id"] == prof["client_id"] for c in calls)  # charged to the new client
    assert prof["data"]["demand_lines"][1]["annual_volume"] == 35000
    fp = prof["field_provenance"]
    assert fp["demand_lines[0].annual_volume"]["source"] == "document:sample_rfp.md#p2"
    assert fp["demand_lines[1].annual_volume"]["confidence"] < 0.8
    assert fp["authority.external_comms_approvers"]["source"].endswith("#p4")
    # every extracted field needs a person's confirmation before the profile can be confirmed
    gaps = api.get(f"/profiles/{prof['id']}/gaps").json()
    assert gaps["blocking"] >= len(fp)
    assert api.post(f"/profiles/{prof['id']}/confirm").status_code == 409
    api.post(f"/profiles/{prof['id']}/fields/confirm-all")
    assert api.post(f"/profiles/{prof['id']}/confirm").json()["status"] == "confirmed"
    dep = api.post(f"/profiles/{prof['id']}/map").json()["deployment"]
    assert len(dep["capabilities"]) == 16
    tree = api.get(f"/provenance/demand_profile/{prof['id']}").json()
    assert {i["entity_type"] for i in tree["derivations"][0]["inputs"]} == {"document", "agent_task"}
    assert api.post("/intake/document", files={"file": ("x.bin", b"\xff\xfe\x00bad", "application/octet-stream")}
                    ).status_code == 422


def test_llm_mapping_review_suggestions_need_a_person(api, mock_gw, sample, sample_profile):
    # A new proposed deployment for the sample client (the fixture's one is already approved).
    prof = api.post(f"/clients/{sample['client_id']}/profiles", json={"data": sample_profile}).json()
    api.post(f"/profiles/{prof['id']}/confirm")
    dep = api.post(f"/profiles/{prof['id']}/map").json()["deployment"]
    assert "C13" not in {c["id"] for c in dep["capabilities"]}
    task = api.post(f"/deployments/{dep['id']}/llm-review").json()
    assert task["status"] == "needs_review"
    sugs = api.get(f"/deployments/{dep['id']}/suggestions").json()
    c13 = next(s for s in sugs if s["capability_id"] == "C13")
    others = [s for s in sugs if s["id"] != c13["id"]]
    # nothing applied yet
    assert "C13" not in {c["id"] for c in api.get(f"/deployments/{dep['id']}").json()["capabilities"]}
    ok = api.post(f"/mapping-suggestions/{c13['id']}/decision", json={"decision": "accept"}).json()
    assert ok["status"] == "accepted"
    after = api.get(f"/deployments/{dep['id']}").json()
    added = next(c for c in after["capabilities"] if c["id"] == "C13")
    assert added["source"] == "llm_review" and "accepted by tester" in added["reason"]
    assert "C13" not in {x["id"] for x in after["excluded"]}
    assert api.post(f"/mapping-suggestions/{c13['id']}/decision", json={"decision": "accept"}).status_code == 409
    for s in others:
        assert api.post(f"/mapping-suggestions/{s['id']}/decision",
                        json={"decision": "reject", "note": "not needed"}).json()["status"] == "rejected"
    api.post(f"/deployments/{dep['id']}/decision", json={"decision": "approve"})
    assert api.post(f"/deployments/{dep['id']}/llm-review").status_code == 409
    actions = {a["action"] for a in api.get("/audit", params={"limit": 1000}).json()}
    assert {"mapping_suggestion.created", "mapping_suggestion.accepted", "deployment.suggestion_applied"} <= actions
    assert api.get("/audit/verify").json()["ok"]


def test_usage_and_budget(api, mock_gw, sample):
    cid = sample["client_id"]
    api.post(f"/clients/{cid}/tasks", json={"agent": "quant"})
    u = {c["client_id"]: c for c in api.get("/usage").json()["clients"]}
    assert u[cid]["calls"] >= 2 and u[cid]["cost_usd"] > 0 and u[cid]["budget_usd"] == 50
    b = api.put(f"/clients/{cid}/budget", json={"monthly_limit_usd": 0.0001}).json()
    assert b["custom"] and b["spent_this_month_usd"] > 0.0001
    t = api.post(f"/clients/{cid}/tasks", json={"agent": "quant"}).json()
    failed = api.get(f"/tasks/{t['id']}").json()
    assert failed["status"] == "failed" and "budget" in failed["last_error"]
    retried = api.post(f"/tasks/{t['id']}/retry").json()
    assert retried["id"] == t["id"]
    assert api.get("/model-routes").json()["routes"]["analysis"]["model"] == "claude-opus-5-5"
    assert len(api.get("/agents").json()) == 7
