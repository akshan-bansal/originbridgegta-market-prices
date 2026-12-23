import pytest

from conftest import days_ago
from iaes.data import provenance
from iaes.data.ingestion import adapters
from iaes.data.ingestion.pipeline import ReviewError, review_observation, run_ingestion
from iaes.data.models import Commodity, Observation, Source


@pytest.fixture()
def setup(session):
    session.add_all([Commodity(code="UREA", name="Urea", unit="t"), Commodity(code="POTASH", name="Potash", unit="t")])
    src = Source(name="test", kind="file")
    session.add(src)
    session.flush()
    return src


def _history(n=8, base=600.0):
    return [{"commodity": "UREA", "province": "ON", "price": base + i, "unit": "t", "currency": "CAD",
             "date": days_ago(10 * (n - i) + 5)} for i in range(n)]


def _ingest(session, src, rows):
    run = run_ingestion(session, source=src, result=adapters.from_records(rows), actor="t")
    obs = session.query(Observation).filter_by(ingestion_run_id=run.id).order_by(Observation.row_number).all()
    return run, obs


def codes(o):
    return [i["code"] for i in o.issues]


def test_good_rows_accepted_and_normalised(session, setup):
    run, obs = _ingest(session, setup, [
        {"Commodity": "urea", "Province": "Ontario", "Price": "$1,200.50", "Unit": "per tonne",
         "Currency": "cad", "Date": days_ago(3)},
        {"commodity": "POTASH", "region": "sk", "value": 450, "unit": "short ton", "currency": "USD",
         "observed_at": days_ago(2)},
    ])
    assert run.rows_accepted == 2 and run.rows_quarantined == 0
    a, b = obs
    assert (a.commodity_code, a.region, a.value, a.unit, a.currency) == ("UREA", "ON", 1200.5, "t", "CAD")
    assert b.region == "SK" and b.unit == "t"
    assert b.value == pytest.approx(450 * 1000 / 907.18474)  # price per short ton -> per tonne


def test_missing_unit_is_assumed_with_warning(session, setup):
    run, (o,) = _ingest(session, setup, [{"commodity": "UREA", "price": 600, "currency": "CAD", "date": days_ago(1)}])
    assert o.status == "accepted" and "unit_assumed" in codes(o)


@pytest.mark.parametrize("row,expected", [
    ({"commodity": "AMMONIA", "price": 1, "currency": "CAD"}, "commodity_unknown"),
    ({"commodity": "UREA", "price": "n/a", "currency": "CAD"}, "value_not_numeric"),
    ({"commodity": "UREA", "price": 600, "unit": "bushel", "currency": "CAD"}, "unit_unknown"),
    ({"commodity": "UREA", "price": -5, "currency": "CAD"}, "value_out_of_range"),
    ({"commodity": "UREA", "price": 600}, "missing_field"),
    ({"commodity": "UREA", "price": 600, "currency": "XYZ"}, "currency_unknown"),
    ({"commodity": "UREA", "price": 600, "currency": "CAD", "date": "2099-01-01"}, "date_in_future"),
    ({"commodity": "UREA", "price": 600, "currency": "CAD", "date": "2001-01-01"}, "stale"),
    ({"commodity": "UREA", "price": 600, "currency": "CAD", "date": "not a date"}, "date_unparseable"),
])
def test_bad_rows_quarantined_not_dropped(session, setup, row, expected):
    row = {"date": days_ago(1), **row}
    run, (o,) = _ingest(session, setup, [row])
    assert run.rows_total == 1 and run.rows_quarantined == 1
    assert o.status == "quarantined" and expected in codes(o)
    assert o.raw == {k: v for k, v in row.items()}


def test_duplicates_in_batch_and_against_store(session, setup):
    row = {"commodity": "UREA", "province": "ON", "price": 600, "currency": "CAD", "date": days_ago(1)}
    _, obs = _ingest(session, setup, [row, dict(row)])
    assert [o.status for o in obs] == ["accepted", "quarantined"] and "duplicate_in_batch" in codes(obs[1])
    _, (again,) = _ingest(session, setup, [dict(row)])
    assert "duplicate_existing" in codes(again)
    _, (conflict,) = _ingest(session, setup, [{**row, "price": 650}])
    assert "conflicting_existing" in codes(conflict)


def test_outlier_vs_history_but_trends_pass(session, setup):
    _ingest(session, setup, _history())
    _, obs = _ingest(session, setup, [
        {"commodity": "UREA", "province": "ON", "price": 6100, "currency": "CAD", "date": days_ago(1)},
        {"commodity": "UREA", "province": "ON", "price": 640, "currency": "CAD", "date": days_ago(2)},
    ])
    assert obs[0].status == "quarantined" and "outlier" in codes(obs[0])
    assert obs[1].status == "accepted"  # a 6% move is a trend, not an outlier


def test_review_rules(session, setup):
    _ingest(session, setup, _history())
    _, (outlier, unknown) = _ingest(session, setup, [
        {"commodity": "UREA", "province": "ON", "price": 6100, "currency": "CAD", "date": days_ago(1)},
        {"commodity": "NOPE", "price": 1, "currency": "CAD", "date": days_ago(1)},
    ])
    with pytest.raises(ReviewError, match="requires a note"):
        review_observation(session, outlier, decision="accept", actor="r")
    review_observation(session, outlier, decision="accept", actor="r", note="Confirmed with supplier invoice")
    assert outlier.status == "accepted" and outlier.reviewed_by == "r"
    with pytest.raises(ReviewError, match="structural"):
        review_observation(session, unknown, decision="accept", actor="r", note="x")
    review_observation(session, unknown, decision="reject", actor="r")
    assert unknown.status == "rejected"
    with pytest.raises(ReviewError):
        review_observation(session, unknown, decision="reject", actor="r")


def test_every_observation_traces_to_run_and_source(session, setup):
    run, (o,) = _ingest(session, setup, [{"commodity": "UREA", "price": 1.2, "unit": "kg", "currency": "CAD",
                                          "date": days_ago(1)}])
    assert o.value == pytest.approx(1200)
    tree = provenance.trace(session, "observation", o.id)
    d = tree["derivations"][0]
    assert d["details"]["conversion"]["from_unit"] == "kg"
    inputs = {(i["entity_type"], i["entity_id"]) for i in d["inputs"]}
    assert inputs == {("ingestion_run", run.id), ("source", setup.id)}
    run_node = next(i for i in d["inputs"] if i["entity_type"] == "ingestion_run")
    assert run_node["derivations"][0]["transform"] == "adapter.records"


def test_csv_and_excel_adapters(tmp_path):
    from openpyxl import Workbook

    csv_res = adapters.from_file(b"\xef\xbb\xbfcommodity,price\nUREA,600\n", "p.csv")
    assert csv_res.rows == [{"commodity": "UREA", "price": "600"}] and len(csv_res.sha256) == 64
    wb = Workbook()
    wb.active.append(["commodity", "price"])
    wb.active.append(["UREA", 600])
    wb.active.append([None, None])
    path = tmp_path / "p.xlsx"
    wb.save(path)
    assert adapters.from_file(path.read_bytes(), "p.xlsx").rows == [{"commodity": "UREA", "price": 600}]
    with pytest.raises(ValueError):
        adapters.from_file(b"x", "p.pdf")
