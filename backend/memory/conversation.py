from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.database.db import Database


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ConversationManager:
    """Manages short-term conversation threads and windowed message history."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def create_conversation(self, title: str = "New conversation") -> int:
        now = _utc_now()
        with self.db.session() as conn:
            cursor = conn.execute(
                "INSERT INTO conversations (title, created_at, updated_at) VALUES (?, ?, ?)",
                (title[:120], now, now),
            )
            return int(cursor.lastrowid)

    def ensure_conversation(self, conversation_id: int | None, title_hint: str = "") -> int:
        if conversation_id is not None:
            with self.db.session() as conn:
                row = conn.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (conversation_id,),
                ).fetchone()
                if row is not None:
                    return int(row["id"])
        title = title_hint.strip()[:60] if title_hint.strip() else "New conversation"
        return self.create_conversation(title=title)

    def add_message(self, conversation_id: int, role: str, content: str) -> int:
        now = _utc_now()
        with self.db.session() as conn:
            cursor = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (conversation_id, role, content, now),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            return int(cursor.lastrowid)

    def get_recent_messages(
        self,
        conversation_id: int,
        limit: int = 8,
    ) -> list[dict[str, str]]:
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT role, content
                FROM messages
                WHERE conversation_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (conversation_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def get_all_messages(self, conversation_id: int) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT id, conversation_id, role, content, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY id ASC
                """,
                (conversation_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT id, title, created_at, updated_at
                FROM conversations
                ORDER BY updated_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


    def get_active_app(self, conversation_id: int) -> str:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT active_app FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
        return str(row["active_app"]) if row and row["active_app"] else ""

    def set_active_app(self, conversation_id: int, active_app: str) -> None:
        now = _utc_now()
        with self.db.session() as conn:
            conn.execute(
                "UPDATE conversations SET active_app = ?, updated_at = ? WHERE id = ?",
                (active_app.strip().lower()[:40], now, conversation_id),
            )
