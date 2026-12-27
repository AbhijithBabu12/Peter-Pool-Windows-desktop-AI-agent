from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from backend.tools.registry import ToolRegistry


class ActionCall(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class MemoryItem(BaseModel):
    category: str = Field(default="fact")
    key: str
    value: str


class AgentPlan(BaseModel):
    intent: Literal["chat", "execute_task", "save_memory", "clarify"]
    reply: str = ""
    actions: list[ActionCall] = Field(default_factory=list, max_length=6)
    memory: MemoryItem | None = None
    followup: bool = False


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract the first valid JSON object from LLM text (handles markdown fences or chatter)."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty response from LLM.")

    # Strip ```json ... ``` fences if present
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Fallback: scan balanced braces from the first '{'
    start = text.find("{")
    if start == -1:
        raise ValueError(f"No JSON object found in LLM output: {raw_text[:160]}")

    depth = 0
    in_string = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start : idx + 1]
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
                break

    raise ValueError(f"Malformed JSON object in LLM output: {raw_text[:160]}")


def validate_plan(raw_text: str, registry: ToolRegistry) -> AgentPlan:
    """Parse and validate a structured AgentPlan against the allowed tool registry."""
    data = extract_json_object(raw_text)
    try:
        plan = AgentPlan.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"Invalid agent plan structure: {exc}") from exc

    for action in plan.actions:
        if not registry.has_tool(action.tool):
            raise ValueError(
                f"Disallowed or unknown tool '{action.tool}'. Allowed: {', '.join(registry.list_names())}."
            )

    return plan
