"""Model gateway: every model call in IAES goes through here.

Responsibilities (SCOPE.md §6 Phase 2):
- route each task class to a model, effort level, token cap, timeout and retry count;
- refuse calls once a client's monthly budget is spent;
- log every call (tokens, cost, latency, outcome, prompt hash) to `model_calls`;
- map provider errors onto transient (retry later) and permanent failures.

Two providers share one interface. `AnthropicProvider` calls Claude on the
Messages API with the official `anthropic` SDK; `MockProvider` (default) is
deterministic, costs nothing, and is what every test uses. Live calls only
happen when IAES_MODEL_PROVIDER=anthropic is set explicitly.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iaes.data.models import ClientBudget, ModelCall

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"

# USD per million tokens: (input, output, cache read, cache write). Anthropic list prices, Nov 2026.
# Used for cost logging and budgets; check https://platform.claude.com/docs/en/about-claude/pricing before relying on them.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-opus-5": (5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-8": (5.00, 25.00, 0.50, 6.25),
}


@dataclass(frozen=True)
class Route:
    model: str = DEFAULT_MODEL
    effort: str = "high"  # low | medium | high | xhigh | max
    max_tokens: int = 16000
    timeout_s: float = 300.0
    max_retries: int = 2  # SDK-level retries; the task state machine retries on top with backoff


# Task class -> route. Every class runs on Claude Opus 5.5; they differ in effort and limits.
# Override with IAES_MODEL_ROUTES='{"review": {"effort": "low"}}'.
DEFAULT_ROUTES: dict[str, Route] = {
    "analysis": Route(effort="high"),
    "review": Route(effort="medium", timeout_s=180.0),
    "extraction": Route(effort="medium"),
    "mapping_review": Route(effort="high"),
    "drafting": Route(effort="medium", timeout_s=180.0),
}


def load_routes() -> dict[str, Route]:
    routes = dict(DEFAULT_ROUTES)
    raw = os.environ.get("IAES_MODEL_ROUTES")
    if raw:
        for cls, over in json.loads(raw).items():
            base = routes.get(cls, Route())
            routes[cls] = Route(**{**base.__dict__, **over})
    return routes


def cost_usd(model: str, usage: dict[str, int]) -> float:
    price = PRICES.get(model)
    if price is None:
        log.warning("No price for model %s; cost logged as 0", model)
        return 0.0
    p_in, p_out, p_read, p_write = price
    return round((usage.get("input_tokens", 0) * p_in + usage.get("output_tokens", 0) * p_out
                  + usage.get("cache_read_tokens", 0) * p_read + usage.get("cache_write_tokens", 0) * p_write)
                 / 1_000_000, 6)


def to_jsonable(obj: Any) -> Any:
    """SDK objects -> plain JSON (for hashing and storage)."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json", exclude_none=True)
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    return obj


def prompt_hash(*, model: str, system: str, messages: list, tools: list, output_schema: dict | None) -> str:
    body = json.dumps({"model": model, "system": system, "messages": to_jsonable(messages), "tools": tools,
                       "schema": output_schema}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- errors


class GatewayError(RuntimeError):
    """Permanent failure: retrying the same request will not help."""


class TransientModelError(GatewayError):
    """Rate limit, overload, timeout or connection failure: retry later with backoff."""


class BudgetExceeded(GatewayError):
    pass


class ModelRefusal(GatewayError):
    pass


# --------------------------------------------------------------------------- request / response


@dataclass
class ModelRequest:
    task_class: str
    system: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] = field(default_factory=list)
    output_schema: dict[str, Any] | None = None
    client_id: str | None = None
    task_id: str | None = None
    mock_key: str | None = None  # which deterministic responder the mock provider uses


@dataclass
class ProviderResult:
    content: list[Any]  # provider-native blocks, appended back to the conversation unchanged
    blocks: list[dict[str, Any]]  # normalised: text and tool_use only
    stop_reason: str | None
    model: str
    usage: dict[str, int]
    request_id: str | None = None


@dataclass
class ModelResponse(ProviderResult):
    prompt_hash: str = ""
    call_id: str = ""
    cost_usd: float = 0.0
    provider: str = ""

    def text(self) -> str:
        return "".join(b["text"] for b in self.blocks if b["type"] == "text")

    def tool_uses(self) -> list[dict[str, Any]]:
        return [b for b in self.blocks if b["type"] == "tool_use"]

    def json(self) -> Any:
        text = self.text().strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise GatewayError(f"Model did not return valid JSON: {exc}") from exc


class Provider(Protocol):
    name: str

    def complete(self, req: ModelRequest, route: Route) -> ProviderResult: ...


# --------------------------------------------------------------------------- providers


class AnthropicProvider:
    """Claude on the Messages API (we host the agent loop; no Managed Agents)."""

    name = "anthropic"

    def __init__(self) -> None:
        import anthropic

        self._anthropic = anthropic
        # Credentials resolve from ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an `ant auth login` profile.
        self._client = anthropic.Anthropic()

    def complete(self, req: ModelRequest, route: Route) -> ProviderResult:
        a = self._anthropic
        output_config: dict[str, Any] = {"effort": route.effort}
        if req.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": req.output_schema}
        params: dict[str, Any] = {
            "model": route.model,
            "max_tokens": route.max_tokens,
            "system": req.system,
            "messages": req.messages,
            "output_config": output_config,
            # Automatic prompt caching: agent loops resend the same prefix every turn.
            "cache_control": {"type": "ephemeral"},
            # On a safety decline, re-run server-side on Anthropic's recommended fallback model.
            "betas": ["server-side-fallback-2026-07-01"],
            "fallbacks": "default",
        }
        if req.tools:
            params["tools"] = req.tools
        client = self._client.with_options(timeout=route.timeout_s, max_retries=route.max_retries)
        transient = tuple(e for e in (getattr(a, n, None) for n in (
            "RateLimitError", "InternalServerError", "OverloadedError", "ServiceUnavailableError",
            "GatewayTimeoutError", "APIConnectionError", "RetryableError")) if e is not None)
        try:
            resp = client.beta.messages.create(**params)
        except transient as exc:
            raise TransientModelError(f"{type(exc).__name__}: {exc}") from exc
        except a.APIStatusError as exc:
            if exc.status_code >= 500:
                raise TransientModelError(f"{type(exc).__name__}: {exc}") from exc
            raise GatewayError(f"{type(exc).__name__} ({exc.status_code}): {exc}") from exc
        except a.AnthropicError as exc:
            raise GatewayError(f"{type(exc).__name__}: {exc}") from exc

        blocks: list[dict[str, Any]] = []
        for b in resp.content:
            if b.type == "text":
                blocks.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
        u = resp.usage
        usage = {
            "input_tokens": u.input_tokens or 0,
            "output_tokens": u.output_tokens or 0,
            "cache_read_tokens": getattr(u, "cache_read_input_tokens", None) or 0,
            "cache_write_tokens": getattr(u, "cache_creation_input_tokens", None) or 0,
        }
        return ProviderResult(content=list(resp.content), blocks=blocks, stop_reason=resp.stop_reason,
                              model=resp.model, usage=usage, request_id=getattr(resp, "_request_id", None))


# --------------------------------------------------------------------------- gateway


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def default_budget_usd() -> float:
    return float(os.environ.get("IAES_DEFAULT_CLIENT_BUDGET_USD", "50"))


def client_spend(session: Session, client_id: str, since: datetime | None = None) -> float:
    stmt = select(func.coalesce(func.sum(ModelCall.cost_usd), 0.0)).where(
        ModelCall.client_id == client_id, ModelCall.ts >= (since or month_start()))
    return float(session.execute(stmt).scalar() or 0.0)


def client_limit(session: Session, client_id: str) -> float:
    b = session.get(ClientBudget, client_id)
    return b.monthly_limit_usd if b else default_budget_usd()


class Gateway:
    def __init__(self, provider: Provider, routes: dict[str, Route] | None = None) -> None:
        self.provider = provider
        self.routes = routes or load_routes()

    def route_for(self, task_class: str) -> Route:
        if task_class not in self.routes:
            raise GatewayError(f"No route for task class '{task_class}'")
        return self.routes[task_class]

    def call(self, session: Session, req: ModelRequest) -> ModelResponse:
        route = self.route_for(req.task_class)
        phash = prompt_hash(model=route.model, system=req.system, messages=req.messages, tools=req.tools,
                            output_schema=req.output_schema)
        rec = ModelCall(client_id=req.client_id, task_id=req.task_id, task_class=req.task_class,
                        provider=self.provider.name, model=route.model, prompt_hash=phash, status="ok")

        if req.client_id:
            spent, limit = client_spend(session, req.client_id), client_limit(session, req.client_id)
            if spent >= limit:
                rec.status = "budget_blocked"
                rec.error = f"Monthly budget ${limit:.2f} reached (spent ${spent:.4f})"
                session.add(rec)
                session.flush()
                raise BudgetExceeded(rec.error)

        t0 = time.perf_counter()
        try:
            result = self.provider.complete(req, route)
        except GatewayError as exc:
            rec.status, rec.error = "error", str(exc)[:2000]
            rec.latency_ms = int((time.perf_counter() - t0) * 1000)
            session.add(rec)
            session.flush()
            raise
        rec.latency_ms = int((time.perf_counter() - t0) * 1000)
        rec.model = result.model or route.model
        rec.request_id = result.request_id
        rec.stop_reason = result.stop_reason
        rec.input_tokens = result.usage.get("input_tokens", 0)
        rec.output_tokens = result.usage.get("output_tokens", 0)
        rec.cache_read_tokens = result.usage.get("cache_read_tokens", 0)
        rec.cache_write_tokens = result.usage.get("cache_write_tokens", 0)
        rec.cost_usd = cost_usd(rec.model, result.usage)
        if result.stop_reason == "refusal":
            rec.status = "refused"
        session.add(rec)
        session.flush()
        if result.stop_reason == "refusal":
            raise ModelRefusal("The model declined this request (and no fallback model accepted it)")
        return ModelResponse(content=result.content, blocks=result.blocks, stop_reason=result.stop_reason,
                             model=rec.model, usage=result.usage, request_id=result.request_id,
                             prompt_hash=phash, call_id=rec.id, cost_usd=rec.cost_usd, provider=self.provider.name)


_gateway: Gateway | None = None


def get_gateway() -> Gateway:
    """Process-wide gateway. Provider comes from IAES_MODEL_PROVIDER (mock unless set to 'anthropic')."""
    global _gateway
    if _gateway is None:
        kind = os.environ.get("IAES_MODEL_PROVIDER", "mock").lower()
        if kind == "anthropic":
            _gateway = Gateway(AnthropicProvider())
        else:
            from iaes.orchestrator.mock import MockProvider

            _gateway = Gateway(MockProvider())
    return _gateway


def set_gateway(gw: Gateway | None) -> None:
    global _gateway
    _gateway = gw
