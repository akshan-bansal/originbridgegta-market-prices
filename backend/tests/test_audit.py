import pytest
from sqlalchemy import text

from iaes.data import audit
from iaes.data.models import AppendOnlyViolation, AuditLog


def test_chain_verifies_and_detects_tampering(session):
    for i in range(3):
        audit.record(session, actor="a", action="x.made", entity_type="x", entity_id=str(i), after={"n": i})
    session.commit()
    assert audit.verify_chain(session).ok

    session.execute(text("UPDATE audit_log SET after = '{\"n\": 99}' WHERE seq = 2"))
    session.commit()
    session.expire_all()
    report = audit.verify_chain(session)
    assert not report.ok and report.first_bad_seq == 2


def test_orm_refuses_update_and_delete(session):
    entry = audit.record(session, actor="a", action="x", entity_type="x", entity_id="1")
    session.commit()
    entry.note = "changed"
    with pytest.raises(AppendOnlyViolation):
        session.flush()
    session.rollback()
    session.delete(session.get(AuditLog, entry.seq))
    with pytest.raises(AppendOnlyViolation):
        session.flush()


def test_actor_type_validated(session):
    with pytest.raises(ValueError):
        audit.record(session, actor="a", actor_type="robot", action="x", entity_type="x", entity_id="1")
