"""Phase 4: surveillance, follow-ups, documents, alerts, approval inbox, outcomes."""

from __future__ import annotations

from datetime import timedelta

import pytest

from iaes.data import db

OPS = "ops.lead@sample.invalid"
CFO = "cfo@sample.invalid"


@pytest.fixture()
def demo(engine, sample):
    from iaes.procurement.fixtures import load_demo

    s = db.session_factory()()
    out = load_demo(s, sample["client_id"], "fixture@example.invalid")
    ids = {"rfq": out["rfq"].id, "comparison": out["comparison"].id}
    s.commit()
    s.close()
    return {**sample, **ids}


def test_scheduled_run_raises_alert_drafts_followup_and_nothing_leaves_until_approved(api, demo):
    """SCOPE Phase 4 done-when, part 1."""
    from iaes.operations import surveillance

    cid = demo["client_id"]
    s = db.session_factory()()
    assert [c for c, _ in surveillance.due(s)] == [cid]
    runs = surveillance.run_due(s)
    s.commit()
    assert len(runs) == 1 and runs[0].trigger == "schedule" and runs[0].status == "completed", runs[0].steps
    run_id = runs[0].id
    assert surveillance.due(s) == []  # weekly cadence (no monitor_market goal): not due again for 7 days
    assert surveillance.due(s, now=runs[0].started_at + timedelta(days=6)) == []
    later = surveillance.due(s, now=runs[0].started_at + timedelta(days=7, minutes=1))
    assert [c for c, _ in later] == [cid]
    s.close()

    run = api.get(f"/clients/{cid}/surveillance-runs").json()[0]
    steps = {st["step"]: st for st in run["steps"]}
    assert steps["Draft document requests"]["status"] == "skipped"  # C16 not in the sample deployment
    assert run["summary"]["alerts"] >= 1 and run["summary"]["drafts"] >= 1

    alerts = api.get(f"/clients/{cid}/alerts").json()
    rules = {a["rule"] for a in alerts}
    assert "above_target_cheaper_quote" in rules  # UREA ON above target while a ranked quote lands below it
    assert "price_signal_single_source" in rules  # POTASH: only one usable qualified supplier
    opp = next(a for a in alerts if a["rule"] == "above_target_cheaper_quote")
    assert opp["kind"] == "opportunity" and opp["value_estimate"] > 0 and opp["surveillance_run_id"] == run_id
    tree = api.get(f"/provenance/alert/{opp['id']}").json()
    assert {"monitor_event", "landed_cost_scenario", "rfq_quote"} <= {i["entity_type"] for i in tree["derivations"][0]["inputs"]}

    inbox = api.get("/inbox", params={"client_id": cid}).json()
    chase = next(a for a in inbox if a["purpose"] == "information_chase")
    assert chase["drafted_by"] == "system:surveillance" and chase["surveillance_run_id"] == run_id
    assert "Gulf Granular" in chase["subject"] and chase["recipients"] == ["export@gulfgranular.invalid"]
    assert all(a["status"] == "pending_approval" and a["delivery_status"] == "not_sent" for a in inbox)

    # Only a named approver can approve; approving still sends nothing
    r = api.post(f"/outbound/{chase['id']}/decision", json={"decision": "approve"},
                 headers={"X-Actor": "someone@else.invalid"})
    assert r.status_code == 409 and "not a named approver" in r.json()["detail"]
    assert api.post(f"/outbound/{chase['id']}/decision", json={"decision": "approve"},
                    headers={"X-Actor": CFO}).status_code == 409  # transactions approver, not comms
    assert api.post(f"/outbound/{chase['id']}/decision", json={"decision": "reject"},
                    headers={"X-Actor": OPS}).status_code == 409  # reject needs a note
    ok = api.post(f"/outbound/{chase['id']}/decision", json={"decision": "approve"}, headers={"X-Actor": OPS}).json()
    assert ok["status"] == "approved" and ok["decided_by"] == OPS and ok["delivery_status"].startswith("held")
    audit = api.get("/audit", params={"entity_type": "outbound_action", "entity_id": chase["id"]}).json()
    assert sorted(a["action"] for a in audit) == ["outbound.approved", "outbound.queued"]

    # Re-running drafts nothing new while the same item is pending or already handled
    again = api.post(f"/clients/{cid}/surveillance/run").json()
    assert again["trigger"] == "manual" and again["summary"]["alerts"] == 0


def test_outcomes_report_per_capability_for_sample_client(api, demo):
    """SCOPE Phase 4 done-when, part 2: the sample client's deployment shows an outcomes report per capability."""
    cid, dep_id = demo["client_id"], demo["deployment_id"]
    api.post(f"/clients/{cid}/surveillance/run")
    alerts = api.get(f"/clients/{cid}/alerts").json()
    api.post(f"/alerts/{alerts[0]['id']}/decision", json={"decision": "act"})
    api.post(f"/alerts/{alerts[1]['id']}/decision", json={"decision": "dismiss", "note": "already handled"})
    events = api.get(f"/clients/{cid}/monitor-events").json()
    api.post(f"/monitor-events/{events[0]['id']}/decision", json={"decision": "acknowledge"})

    rep = api.get(f"/deployments/{dep_id}/outcomes").json()
    caps = {c["id"]: c for c in rep["capabilities"]}
    dep = api.get(f"/deployments/{dep_id}").json()
    assert set(caps) == {c["id"] for c in dep["capabilities"]}  # one row per enabled capability
    assert caps["C17"]["metrics"]["acted"] == 1 and caps["C17"]["metrics"]["dismissed"] == 1
    assert caps["C17"]["feedback"]["rate"] == 0.5
    assert caps["C12"]["metrics"]["acknowledged"] == 1 and caps["C12"]["metrics"]["alert_precision"] == 1.0
    sav = {s["commodity"]: s for s in caps["C11"]["metrics"]["savings"]}
    assert sav["UREA"]["basis"].startswith("no baseline recorded") and sav["UREA"]["saving_per_t"] == pytest.approx(620 - 602.97, abs=0.01)
    assert caps["C10"]["metrics"]["supplier_response_rate"] == 1.0  # both invited suppliers quoted
    assert caps["C15"]["metrics"]["drafted"] >= 1 and caps["C18"]["metrics"]["sent"] == 0
    assert caps["C14"]["metrics"]["runs"] == 1
    assert caps["C4"]["metrics"]["tasks"] == 0 and caps["C4"]["feedback"]["rate"] is None
    rules = {r["rule"]: r for r in rep["rules"]}
    assert {"R12", "R17", "R10", "R11"} <= set(rules) and rules["R17"]["evidence"] == 2
    assert rep["headline"]["outbound_sent"] == 0 and rep["headline"]["annual_savings_found"] > 0

    # A recorded baseline replaces the target as the savings reference; snapshots are stored
    api.put(f"/clients/{cid}/baselines/UREA", json={"landed_cost": 650, "currency": "CAD", "source": "Incumbent invoice Nov 2026"})
    snap = api.post(f"/deployments/{dep_id}/outcomes/snapshot").json()
    sav = {s["commodity"]: s for s in next(c for c in snap["report"]["capabilities"] if c["id"] == "C11")["metrics"]["savings"]}
    assert sav["UREA"]["baseline"] == 650 and sav["UREA"]["annual_saving"] == pytest.approx((650 - 602.97) * 60000, abs=1)
    assert len(api.get(f"/deployments/{dep_id}/outcomes/snapshots").json()) == 2  # the run's + this one


def test_rfq_dispatch_and_purchase_order_need_named_approvers(api, demo):
    rfq = demo["rfq"]
    items = api.post(f"/rfqs/{rfq}/dispatch").json()
    assert len(items) == 2 and {i["kind"] for i in items} == {"rfq_dispatch"}
    assert api.get(f"/rfqs/{rfq}").json()["status"] == "dispatch_pending"
    assert api.post(f"/rfqs/{rfq}/dispatch").status_code == 409
    api.post(f"/outbound/{items[0]['id']}/decision", json={"decision": "approve"}, headers={"X-Actor": OPS})
    assert api.get(f"/rfqs/{rfq}").json()["status"] == "dispatch_approved"

    sc = api.get(f"/landed-cost/{demo['comparison']}").json()
    best = sc["rows"][0]
    po = api.post(f"/landed-cost/{sc['id']}/purchase-order", json={"quote_id": best["quote_id"]}).json()
    assert po["kind"] == "purchase_order" and po["approver_group"] == "transactions"
    assert po["amount"] == 392 * 4000 and po["allowed_approvers"] == [CFO]  # over the 50k CAD threshold
    assert "DRAFT: not issued" in po["body"]
    assert api.post(f"/outbound/{po['id']}/decision", json={"decision": "approve"}, headers={"X-Actor": OPS}).status_code == 409
    # The drafter (tester) can cancel; nobody else can
    assert api.post(f"/outbound/{po['id']}/decision", json={"decision": "cancel"}, headers={"X-Actor": CFO}).status_code == 409
    assert api.post(f"/outbound/{po['id']}/decision", json={"decision": "cancel"}).json()["status"] == "cancelled"


def test_document_collection(api, engine, sample_profile):
    prof = dict(sample_profile, compliance={**sample_profile["compliance"], "certifications": ["ISO 14001"]},
                company={**sample_profile["company"], "name": "Certified Buyer (sample)"})
    cid = api.post("/clients", json={"name": "Certified Buyer (sample)"}).json()["id"]
    pid = api.post(f"/clients/{cid}/profiles", json={"data": prof}).json()["id"]
    api.post(f"/profiles/{pid}/confirm")
    dep = api.post(f"/profiles/{pid}/map").json()["deployment"]
    assert "C16" in {c["id"] for c in dep["capabilities"]}
    api.post(f"/deployments/{dep['id']}/decision", json={"decision": "approve"})
    s = db.session_factory()()
    from iaes.orchestrator.fixtures import load_suppliers
    load_suppliers(s, "fixture")
    s.commit()
    s.close()
    sups = {x["legal_name"]: x["id"] for x in api.get("/suppliers").json()}
    north = sups["Northgate Nitrogen LLC (sample)"]
    assert api.post(f"/clients/{cid}/suppliers/{north}/documents/checklist").status_code == 409  # dossier first
    d = api.post(f"/clients/{cid}/dossiers", json={"supplier_id": north}).json()
    assert d["recommendation"] == "needs_documents"  # ISO 14001 missing
    docs = api.post(f"/clients/{cid}/suppliers/{north}/documents/checklist").json()
    names = {x["name"]: x for x in docs}
    assert names["Certificate: ISO 14001"]["status"] == "missing" and "Certificate of origin" in names

    req = api.post(f"/clients/{cid}/suppliers/{north}/documents/request").json()
    assert req["purpose"] == "document_request" and "ISO 14001" in req["body"] and req["status"] == "pending_approval"
    assert api.get(f"/clients/{cid}/documents").json()[0]["status"] == "missing"  # nothing requested until approved
    api.post(f"/outbound/{req['id']}/decision", json={"decision": "approve"}, headers={"X-Actor": OPS})
    docs = {x["name"]: x for x in api.get(f"/clients/{cid}/documents").json()}
    assert docs["Certificate: ISO 14001"]["status"] == "requested"

    sds = docs["Safety data sheet (SDS)"]
    r = api.post(f"/supplier-documents/{sds['id']}/receive", files={"file": ("northgate_sds.pdf", b"%PDF-1.7 test", "application/pdf")},
                 data={"expires_at": "2030-01-01"}).json()
    assert r["status"] == "received" and all(c["ok"] for c in r["checks"])
    assert api.post(f"/supplier-documents/{sds['id']}/verify", json={"accept": True}).json()["status"] == "verified"
    iso = docs["Certificate: ISO 14001"]
    r = api.post(f"/supplier-documents/{iso['id']}/receive", files={"file": ("scan.exe", b"MZ", "application/octet-stream")},
                 data={"expires_at": "2020-01-01"}).json()
    failed = {c["check"] for c in r["checks"] if not c["ok"]}
    assert {"file type", "not expired", "matches document type"} <= failed
    assert api.post(f"/supplier-documents/{iso['id']}/verify", json={"accept": True}).status_code == 409
    assert api.post(f"/supplier-documents/{iso['id']}/verify", json={"accept": False, "note": "wrong file"}).json()["status"] == "rejected"
    # The next request asks again for the rejected one
    again = api.post(f"/clients/{cid}/suppliers/{north}/documents/request").json()
    assert "could not be accepted" in again["body"]


def test_agents_have_no_send_or_transact_capability():
    """Hard rule: agent tools are read-only, and nothing in the codebase delivers outbound items."""
    import inspect
    import pkgutil

    import iaes
    from iaes.orchestrator.registry import all_specs
    from iaes.orchestrator.tools import TOOLS

    words = ("send", "email", "dispatch", "transfer", "pay", "order", "post_", "smtp", "webhook")
    names = set(TOOLS) | {t for spec in all_specs() for t in spec.tools}
    assert names and names <= set(TOOLS)  # agents can only use the registered tools
    for name in names:
        assert name.startswith(("get_", "list_", "compute_")), name
        assert not any(w in name for w in words), name
    # No module imports a mail or HTTP-posting client
    for mod in pkgutil.walk_packages(iaes.__path__, "iaes."):
        src = inspect.getsource(__import__(mod.name, fromlist=["_"]))
        assert "smtplib" not in src and "requests.post" not in src and "httpx.post" not in src, mod.name


def test_alert_and_event_decisions_need_notes_to_dismiss(api, demo):
    cid = demo["client_id"]
    api.post(f"/clients/{cid}/alerts/evaluate")
    a = api.get(f"/clients/{cid}/alerts").json()[0]
    assert api.post(f"/alerts/{a['id']}/decision", json={"decision": "dismiss"}).status_code == 409
    assert api.post(f"/alerts/{a['id']}/decision", json={"decision": "act"}).json()["status"] == "acted"
    assert api.post(f"/alerts/{a['id']}/decision", json={"decision": "act"}).status_code == 409


def test_surveillance_needs_c14(api, engine, sample_profile):
    prof = dict(sample_profile, preferences={**sample_profile["preferences"], "max_tier": "advise"})
    cid = api.post("/clients", json={"name": "Advise only"}).json()["id"]
    pid = api.post(f"/clients/{cid}/profiles", json={"data": prof}).json()["id"]
    api.post(f"/profiles/{pid}/confirm")
    dep = api.post(f"/profiles/{pid}/map").json()["deployment"]
    api.post(f"/deployments/{dep['id']}/decision", json={"decision": "approve"})
    assert api.post(f"/clients/{cid}/surveillance/run").status_code == 409
    assert api.get("/surveillance/due").json() == []
