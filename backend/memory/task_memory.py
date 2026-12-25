from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from backend.database.db import Database


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskMemory:
    """Tracks agent tasks and per-tool execution logs."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def create_task(self, conversation_id: int | None, title: str) -> int:
        now = _utc_now()
        with self.db.session() as conn:
            cursor = conn.execute(
                """
                INSERT INTO tasks (conversation_id, title, status, result_summary, created_at, updated_at)
                VALUES (?, ?, 'running', '', ?, ?)
                """,
                (conversation_id, title[:200], now, now),
            )
            return int(cursor.lastrowid)

    def finish_task(self, task_id: int, status: str, result_summary: str) -> None:
        now = _utc_now()
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, result_summary = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, result_summary[:1000], now, task_id),
            )

    def log_tool(
        self,
        task_id: int | None,
        conversation_id: int | None,
        tool_name: str,
        arguments: dict[str, Any],
        status: str,
        output: str,
    ) -> int:
        now = _utc_now()
        with self.db.session() as conn:
            cursor = conn.execute(
                """
                INSERT INTO tool_logs (task_id, conversation_id, tool_name, arguments_json, status, output, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    conversation_id,
                    tool_name,
                    json.dumps(arguments, ensure_ascii=False),
                    status,
                    output[:2000],
                    now,
                ),
            )
            return int(cursor.lastrowid)

    def list_tasks(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT id, conversation_id, title, status, result_summary, created_at, updated_at
                FROM tasks
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_tool_logs(self, task_id: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            if task_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, task_id, conversation_id, tool_name, arguments_json, status, output, created_at
                    FROM tool_logs
                    WHERE task_id = ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (task_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, task_id, conversation_id, tool_name, arguments_json, status, output, created_at
                    FROM tool_logs
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]
