"""Agent registry: what each agent is, which capability it belongs to, how it is prompted and checked."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from iaes.orchestrator.tools import ToolContext


@dataclass(frozen=True)
class AgentSpec:
    name: str
    title: str
    description: str
    task_class: str  # gateway route
    system_prompt: str
    output_schema: dict[str, Any]
    build_prompt: Callable[[dict[str, Any], ToolContext], str | list[dict[str, Any]]]
    capability_id: str | None = None  # agent may only run for clients whose approved deployment enables this
    tools: tuple[str, ...] = ()
    version: str = "1.0"
    reviewed: bool = True  # independent review + confidence scoring (C8)
    input_schema: dict[str, Any] = field(default_factory=dict)  # for the UI: field -> description
    max_turns: int = 8
    validator: Any = None  # pydantic model the final output must match
    # Called after a valid output, before review: (session, task, execution) -> output. Used to create profiles etc.
    on_success: Callable[..., Any] | None = None


REGISTRY: dict[str, AgentSpec] = {}


def register(spec: AgentSpec) -> AgentSpec:
    REGISTRY[spec.name] = spec
    return spec


def get_spec(name: str) -> AgentSpec:
    _load()
    if name not in REGISTRY:
        raise KeyError(f"Unknown agent '{name}'")
    return REGISTRY[name]


def all_specs() -> list[AgentSpec]:
    _load()
    return list(REGISTRY.values())


def _load() -> None:
    # Importing the agent modules registers their specs and mock responders.
    from iaes.orchestrator import agents, intake, mapping_review  # noqa: F401
