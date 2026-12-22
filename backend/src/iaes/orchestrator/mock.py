"""Deterministic mock provider. Used by every test and by default in development; costs nothing.

Each agent registers a responder keyed by its name. A responder looks at the
conversation so far and returns either tool calls to make or the final JSON
output. Token counts are estimated from text length and priced at the routed
model's rates, so budgets and cost logging behave as they would live.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from iaes.orchestrator.gateway import (
    GatewayError,
    ModelRequest,
    ProviderResult,
    Route,
    TransientModelError,
)


@dataclass
class MockTurn:
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    output: Any = None  # final JSON output (when no tool calls)
    refuse: bool = False


Responder = Callable[[ModelRequest], MockTurn]
RESPONDERS: dict[str, Responder] = {}


def responder(name: str) -> Callable[[Responder], Responder]:
    def deco(fn: Responder) -> Responder:
        RESPONDERS[name] = fn
        return fn
    return deco


def tool_results(messages: list[dict[str, Any]]) -> dict[str, list[Any]]:
    """Map tool name -> parsed results returned so far in this conversation."""
    names: dict[str, str] = {}
    out: dict[str, list[Any]] = {}
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            b = b if isinstance(b, dict) else (b.model_dump() if hasattr(b, "model_dump") else {})
            if b.get("type") == "tool_use":
                names[b["id"]] = b["name"]
            elif b.get("type") == "tool_result":
                raw = b.get("content")
                try:
                    val = json.loads(raw) if isinstance(raw, str) else raw
                except json.JSONDecodeError:
                    val = raw
                out.setdefault(names.get(b["tool_use_id"], "?"), []).append(val)
    return out


def first_user_text(req: ModelRequest) -> str:
    c = req.messages[0]["content"]
    if isinstance(c, str):
        return c
    return "".join(b.get("text", "") for b in c if isinstance(b, dict))


class MockProvider:
    name = "mock"

    def __init__(self) -> None:
        self._failures: list[str] = []  # queued simulated failures: "transient" | "permanent" | "refusal"
        self.calls = 0

    def fail_next(self, kind: str, times: int = 1) -> None:
        self._failures.extend([kind] * times)

    def complete(self, req: ModelRequest, route: Route) -> ProviderResult:
        self.calls += 1
        if self._failures:
            kind = self._failures.pop(0)
            if kind == "transient":
                raise TransientModelError("Mock: simulated overload (529)")
            if kind == "permanent":
                raise GatewayError("Mock: simulated bad request (400)")
            if kind == "refusal":
                return self._result([], "refusal", route, req, "")
        fn = RESPONDERS.get(req.mock_key or "")
        if fn is None:
            raise GatewayError(f"Mock provider has no responder for '{req.mock_key}'")
        turn = fn(req)
        if turn.refuse:
            return self._result([], "refusal", route, req, "")
        if turn.tool_calls:
            n = sum(1 for m in req.messages if m["role"] == "assistant")
            blocks = [{"type": "tool_use", "id": f"toolu_mock_{n}_{i}", "name": name, "input": inp}
                      for i, (name, inp) in enumerate(turn.tool_calls)]
            return self._result(blocks, "tool_use", route, req, json.dumps(turn.tool_calls))
        text = json.dumps(turn.output)
        return self._result([{"type": "text", "text": text}], "end_turn", route, req, text)

    @staticmethod
    def _result(blocks: list[dict[str, Any]], stop: str, route: Route, req: ModelRequest, out_text: str) -> ProviderResult:
        prompt = req.system + json.dumps(req.messages, default=str) + json.dumps(req.tools)
        usage = {"input_tokens": len(prompt) // 4, "output_tokens": max(1, len(out_text) // 4),
                 "cache_read_tokens": 0, "cache_write_tokens": 0}
        return ProviderResult(content=blocks, blocks=blocks, stop_reason=stop, model=route.model, usage=usage,
                              request_id="mock")
