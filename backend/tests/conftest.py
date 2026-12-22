from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iaes.data import db
from iaes.data.models import Base

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


@pytest.fixture()
def engine():
    eng = db.configure("sqlite://")
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)


@pytest.fixture()
def session(engine):
    s = db.session_factory()()
    yield s
    s.rollback()
    s.close()


@pytest.fixture()
def api(engine):
    from iaes.api.main import create_app

    with TestClient(create_app(), headers={"X-Actor": "tester@example.invalid"}) as c:
        yield c


@pytest.fixture()
def sample_profile() -> dict:
    return json.loads((SAMPLES / "sample_client_profile.json").read_text(encoding="utf-8"))["data"]


def days_ago(n: int) -> str:
    return (datetime.now(UTC) - timedelta(days=n)).date().isoformat()


@pytest.fixture()
def mock_gw():
    """Deterministic, free model gateway; also installed as the app's gateway."""
    from iaes.orchestrator.gateway import Gateway, set_gateway
    from iaes.orchestrator.mock import MockProvider

    gw = Gateway(MockProvider())
    set_gateway(gw)
    yield gw
    set_gateway(None)


@pytest.fixture()
def sample(engine):
    """Sample client approved, prices ingested, suppliers registered (committed)."""
    from iaes.orchestrator.fixtures import load_sample

    s = db.session_factory()()
    ctx = load_sample(s, actor="fixture@example.invalid")
    s.commit()
    ids = {"client_id": ctx["client"].id, "profile_id": ctx["profile"].id, "deployment_id": ctx["deployment"].id,
           "source_id": ctx["source"].id}
    s.close()
    return ids
