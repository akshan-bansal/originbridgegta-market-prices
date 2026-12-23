import copy

from iaes.mapping.mapper import map_profile
from iaes.mapping.profile import DemandProfileData, find_gaps


def ids(result):
    return {c["id"] for c in result.capabilities}


def test_worked_example_matches_scope(sample_profile):
    r = map_profile(DemandProfileData.model_validate(sample_profile))
    # SCOPE.md 4.4: C1-C12 + operations; C13 and C16 left off with reasons.
    assert ids(r) == {f"C{i}" for i in range(1, 13)} | {"C14", "C15", "C17", "C18", "C19", "C20", "C21"}
    excluded = {c["id"]: c["reason"] for c in r.excluded}
    assert set(excluded) == {"C13", "C16"}
    assert all(reason for reason in excluded.values())
    caps = {c["id"]: c for c in r.capabilities}
    assert caps["C12"]["config"]["regions"] == ["ON", "SK", "AB"]
    assert caps["C12"]["tier"] == "monitor" and caps["C11"]["tier"] == "advise"
    assert caps["C1"]["status"] == "built" and caps["C4"]["status"] == "built"  # agents built in M3
    assert "cross_border" in caps["C11"]["triggered_by"]
    assert "named person" in r.client_summary


def test_every_capability_is_either_enabled_or_explained(sample_profile):
    r = map_profile(DemandProfileData.model_validate(sample_profile))
    assert ids(r) | {c["id"] for c in r.excluded} == {f"C{i}" for i in range(1, 22)}
    assert not ids(r) & {c["id"] for c in r.excluded}


def test_operate_requires_named_approvers(sample_profile):
    p = copy.deepcopy(sample_profile)
    p["authority"]["external_comms_approvers"] = []
    r = map_profile(DemandProfileData.model_validate(p))
    assert not ids(r) & {"C14", "C15", "C16", "C18"}
    assert r.warnings and "approvers" in r.warnings[0]


def test_max_tier_caps_everything(sample_profile):
    p = copy.deepcopy(sample_profile)
    p["preferences"]["max_tier"] = "monitor"
    r = map_profile(DemandProfileData.model_validate(p))
    assert all(c["tier"] in ("core", "monitor") for c in r.capabilities)
    assert "C18" not in ids(r)


def test_seller_with_certifications(sample_profile):
    p = copy.deepcopy(sample_profile)
    p["company"]["role"] = "seller"
    p["compliance"]["certifications"] = ["ISO 9001"]
    r = map_profile(DemandProfileData.model_validate(p))
    assert {"C13", "C16"} <= ids(r)


def test_domestic_monitor_only_client():
    p = DemandProfileData.model_validate({
        "company": {"name": "Domestic Co", "hq_country": "CA"},
        "demand_lines": [{"commodity_code": "wheat"}],
        "current_state": {"existing_suppliers": ["a", "b", "c"]},
        "goals": ["monitor_market"],
        "preferences": {"max_tier": "monitor"},
    })
    r = map_profile(p)
    assert ids(r) == {"C1", "C2", "C3", "C4", "C8", "C12", "C17", "C21"}
    assert {c["id"]: c for c in r.capabilities}["C12"]["config"]["cadence"] == "daily"


def test_dependencies_are_pulled_in():
    p = DemandProfileData.model_validate({
        "company": {"name": "X", "hq_country": "CA"},
        "demand_lines": [{"commodity_code": "UREA"}],
        "geography": {"origins": ["US"]},
        "current_state": {"existing_suppliers": ["a", "b", "c"]},
        "goals": ["monitor_market"],
    })
    caps = {c["id"]: c for c in map_profile(p).capabilities}
    assert "C11" in caps and "C6" in caps and caps["C6"]["reason"].startswith("Required by C11")


def test_gaps():
    p = DemandProfileData.model_validate({"company": {"name": "X"}, "demand_lines": [{"commodity_code": "UREA"}],
                                          "preferences": {"max_tier": "operate"}})
    gaps = find_gaps(p, {"goals": {"source": "document:rfp.pdf#p2", "confidence": 0.5}})
    blocking = {g["field"] for g in gaps if g["blocking"]}
    assert {"company.hq_country", "goals", "authority.external_comms_approvers"} <= blocking
    assert any(g["field"] == "demand_lines[0].annual_volume" and not g["blocking"] for g in gaps)
