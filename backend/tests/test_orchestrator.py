"""M3: gateway, task state machine, retries, idempotency, review/confidence, provenance, evals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from iaes.data import provenance
from iaes.data.models import AuditLog, ClientBudget, ModelCall
from iaes.orchestrator import runner
from iaes.orchestrator.evals import run_evals
from iaes.orchestrator.fixtures import SAMPLES, load_sample
from iaes.orchestrator.gateway import AnthropicProvider, Gateway, ModelRequest, Route, cost_usd


def test_market_agent_produces_reviewed_scored_cited_output(session, mock_gw):
    ctx = load_sample(session)
    task, created = runner.enqueue(session, agent="market", client_id=ctx["client"].id, input={}, actor="am")
    assert created and task.status == "queued"
    runner.run_task(session, task, mock_gw)
    assert task.status == "needs_review"
    assert task.review["verdict"] == "pass"
    assert 0.7 <= task.confidence <= 1 and task.confidence_breakdown["citation_validity"] == 1.0
    assert all(f["evidence"] for f in task.output["findings"])
    assert {c["entity_type"] for c in task.citations} == {"observation"}
    # model + prompt hash recorded in provenance, inputs trace to observations -> ingestion run -> source
    tree = provenance.trace(session, "agent_task", task.id)
    d = tree["derivations"][0]
    assert d["model"] == "claude-opus-5-5" and len(d["prompt_hash"]) == 64
    obs = d["inputs"][0]
    assert obs["entity_type"] == "observation" and obs["derivations"][0]["inputs"]
    # every model call logged with tokens and cost, agent + reviewer task classes
    calls = runner.task_calls(session, task.id)
    assert {c.task_class for c in calls} == {"analysis", "review"}
    assert all(c.cost_usd > 0 and c.input_tokens > 0 and c.provider == "mock" for c in calls)
    # a person decides
    with pytest.raises(runner.TaskError):
        runner.decide(session, task, decision="reject", actor="am")  # note required
    runner.decide(session, task, decision="approve", actor="am", note="Looks right")
    assert task.status == "approved" and task.decided_by == "am"
    with pytest.raises(runner.TaskError):
        runner.decide(session, task, decision="approve", actor="am")


def test_capability_gate_and_idempotency(session, mock_gw):
    ctx = load_sample(session)
    cid = ctx["client"].id
    t1, c1 = runner.enqueue(session, agent="quant", client_id=cid, input={"commodity": "UREA"}, actor="a",
                            idempotency_key="k-1")
    t2, c2 = runner.enqueue(session, agent="quant", client_id=cid, input={"commodity": "UREA"}, actor="a",
                            idempotency_key="k-1")
    assert c1 and not c2 and t1.id == t2.id
    with pytest.raises(runner.TaskError, match="different request"):
        runner.enqueue(session, agent="quant", client_id=cid, input={"commodity": "POTASH"}, actor="a",
                       idempotency_key="k-1")
    with pytest.raises(runner.TaskError, match="Unknown agent"):
        runner.enqueue(session, agent="nope", client_id=cid, input={}, actor="a")
    # a client without an approved deployment cannot run agents
    from iaes.mapping import lifecycle as L
    other = L.create_client(session, name="Other", actor="a")
    with pytest.raises(runner.TaskError, match="not enabled"):
        runner.enqueue(session, agent="market", client_id=other.id, input={}, actor="a")


def test_transient_errors_back_off_then_succeed_or_fail(session, mock_gw, monkeypatch):
    monkeypatch.setenv("IAES_TASK_BACKOFF_BASE", "60")
    ctx = load_sample(session)
    task, _ = runner.enqueue(session, agent="market", client_id=ctx["client"].id, input={}, actor="a")
    mock_gw.provider.fail_next("transient")
    runner.run_task(session, task, mock_gw)
    assert task.status == "queued" and task.attempts == 1 and "overload" in task.last_error
    assert task.next_attempt_at > datetime.now(UTC) + timedelta(seconds=50)
    assert runner.process_due(session, mock_gw) == []  # backoff not elapsed
    done = runner.process_due(session, mock_gw, now=datetime.now(UTC) + timedelta(minutes=2))
    assert [t.id for t in done] == [task.id] and task.status == "needs_review" and task.attempts == 2

    t2, _ = runner.enqueue(session, agent="market", client_id=ctx["client"].id, input={}, actor="a", max_attempts=2)
    mock_gw.provider.fail_next("transient", 2)
    runner.run_task(session, t2, mock_gw)
    runner.process_due(session, mock_gw, now=datetime.now(UTC) + timedelta(hours=1))
    last_note = session.execute(select(AuditLog.note).where(AuditLog.entity_id == t2.id)
                                .order_by(AuditLog.seq.desc())).scalars().first()
    assert t2.status == "failed" and "retries exhausted" in last_note
    runner.retry(session, t2, actor="a")
    assert t2.status == "queued" and t2.attempts == 0


def test_permanent_errors_and_refusals_fail_without_retry(session, mock_gw):
    ctx = load_sample(session)
    for kind, text in (("permanent", "bad request"), ("refusal", "declined")):
        t, _ = runner.enqueue(session, agent="supplier", client_id=ctx["client"].id, input={}, actor="a")
        mock_gw.provider.fail_next(kind)
        runner.run_task(session, t, mock_gw)
        assert t.status == "failed" and t.attempts == 1 and text in t.last_error
    statuses = {c.status for c in session.query(ModelCall).all()}
    assert statuses == {"error", "refused"}


def test_budget_blocks_calls(session, mock_gw):
    ctx = load_sample(session)
    cid = ctx["client"].id
    session.add(ClientBudget(client_id=cid, monthly_limit_usd=0.0, updated_by="cfo"))
    session.flush()
    t, _ = runner.enqueue(session, agent="market", client_id=cid, input={}, actor="a")
    runner.run_task(session, t, mock_gw)
    assert t.status == "failed" and "budget exceeded" in t.last_error
    assert session.query(ModelCall).filter_by(status="budget_blocked").count() == 1


def test_low_confidence_when_review_fails(session, mock_gw, monkeypatch):
    from iaes.orchestrator import mock as M

    ctx = load_sample(session)
    original = M.RESPONDERS["market"]

    def sloppy(req):  # an agent that cites nothing
        turn = original(req)
        if turn.output:
            for f in turn.output["findings"]:
                f["evidence"] = []
        return turn
    monkeypatch.setitem(M.RESPONDERS, "market", sloppy)
    t, _ = runner.enqueue(session, agent="market", client_id=ctx["client"].id, input={}, actor="a")
    runner.run_task(session, t, mock_gw)
    assert t.status == "needs_review"  # still goes to a person, flagged
    assert t.review["verdict"] == "fail" and t.confidence <= 0.3 and t.confidence_breakdown["low_confidence"]


def test_eval_sets_pass_on_mock(session, mock_gw):
    ctx = load_sample(session)
    ctx["samples"] = SAMPLES
    report = run_evals(session, mock_gw, ctx)
    assert set(report["agents"]) == {"market", "supplier", "quant", "compliance", "intake", "mapping_reviewer"}
    failed = [(r["agent"], r["case"], [c for c in r["checks"] if not c["passed"]]) for r in report["results"]
              if not r["passed"]]
    assert not failed, failed


def test_cost_table():
    assert cost_usd("claude-opus-5-5", {"input_tokens": 1_000_000, "output_tokens": 100_000}) == 6.0
    assert cost_usd("unknown-model", {"input_tokens": 10}) == 0.0


class _FakeMessages:
    def __init__(self):
        self.params = None

    def create(self, **params):
        from types import SimpleNamespace as NS

        self.params = params
        return NS(content=[NS(type="text", text='{"ok": true}')], stop_reason="end_turn", model="claude-opus-5-5",
                  usage=NS(input_tokens=100, output_tokens=10, cache_read_input_tokens=50,
                           cache_creation_input_tokens=0))


def test_anthropic_provider_request_shape_without_network(session):
    """Check what we would send to Claude, using a stub client (no network, no cost)."""
    import anthropic
    from types import SimpleNamespace as NS

    fake = _FakeMessages()
    prov = object.__new__(AnthropicProvider)
    prov._anthropic = anthropic
    prov._client = NS(with_options=lambda **kw: NS(beta=NS(messages=fake), opts=kw))
    gw = Gateway(prov)
    resp = gw.call(session, ModelRequest(task_class="analysis", system="sys", messages=[{"role": "user", "content": "hi"}],
                                         output_schema={"type": "object"}, tools=[{"name": "t"}]))
    p = fake.params
    assert p["model"] == "claude-opus-5-5" and p["output_config"]["effort"] == "high"
    assert p["output_config"]["format"]["type"] == "json_schema"
    assert p["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in p["betas"]
    assert "thinking" not in p and "temperature" not in p and p["tools"] == [{"name": "t"}]
    assert resp.json() == {"ok": True} and resp.usage["cache_read_tokens"] == 50
    assert resp.cost_usd == pytest.approx((100 * 4 + 10 * 20 + 50 * 0.2) / 1e6)


def test_routes_are_overridable(monkeypatch):
    from iaes.orchestrator.gateway import load_routes

    monkeypatch.setenv("IAES_MODEL_ROUTES", '{"review": {"effort": "low"}}')
    r = load_routes()
    assert r["review"] == Route(effort="low", timeout_s=180.0) and r["analysis"].model == "claude-opus-5-5"


def test_tool_errors_return_to_model_not_crash(session, mock_gw):
    from iaes.orchestrator.tools import TOOLS, ToolContext, ToolError

    ctx = ToolContext(session=session, client_id=None)
    with pytest.raises(ToolError):
        TOOLS["get_demand_profile"].run(ctx, {})
    assert TOOLS["get_price_summary"].run(ctx, {"commodity": "NONE"})["regions"] == {}
    assert all(t.schema()["input_schema"]["additionalProperties"] is False for t in TOOLS.values())
