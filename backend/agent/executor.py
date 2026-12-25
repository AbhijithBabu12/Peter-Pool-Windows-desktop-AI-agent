from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from backend.agent.validator import ActionCall
from backend.memory.task_memory import TaskMemory
from backend.tools.registry import ToolRegistry


@dataclass
class StepResult:
    tool: str
    arguments: dict[str, Any]
    status: str  # "success" | "blocked" | "error"
    output: Any

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "arguments": self.arguments,
            "status": self.status,
            "output": self.output,
        }


class ToolExecutor:
    """Executes validated tool calls sequentially and records task logs."""

    def __init__(self, registry: ToolRegistry, task_memory: TaskMemory) -> None:
        self.registry = registry
        self.task_memory = task_memory

    def execute_actions(
        self,
        actions: list[ActionCall],
        task_id: int | None,
        conversation_id: int | None,
    ) -> list[StepResult]:
        results: list[StepResult] = []
        opened_notepad_in_task = False

        for action in actions:
            args = dict(action.arguments)

            # Give newly launched Windows apps a moment to create their window,
            # and open a clean tab in Notepad before typing so restored tabs aren't overwritten.
            if action.tool == "type_text" and opened_notepad_in_task:
                args.setdefault("target_window", "Notepad")
                args.setdefault("new_tab", True)

            try:
                output = self.registry.execute(action.tool, args)
                status = "success"
                if (
                    action.tool == "open_application"
                    and str(args.get("application", "")).strip().lower() == "notepad"
                ):
                    opened_notepad_in_task = True
                    time.sleep(0.6)
            except PermissionError as exc:
                output = {"error": str(exc)}
                status = "blocked"
            except Exception as exc:
                output = {"error": str(exc)}
                status = "error"

            self.task_memory.log_tool(
                task_id=task_id,
                conversation_id=conversation_id,
                tool_name=action.tool,
                arguments=args,
                status=status,
                output=json.dumps(output, ensure_ascii=False),
            )
            results.append(
                StepResult(
                    tool=action.tool,
                    arguments=args,
                    status=status,
                    output=output,
                )
            )
        return results
