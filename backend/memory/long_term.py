from __future__ import annotations

from datetime import datetime, timezone
import re
import sqlite3
from typing import Any

from backend.database.db import Database


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LongTermMemory:
    """Stores durable user preferences, projects, and facts across sessions."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def save(self, category: str, key: str, value: str) -> dict[str, Any]:
        clean_cat = category.strip().lower()[:40] or "fact"
        clean_key = key.strip().lower()[:80]
        clean_val = value.strip()[:500]
        if not clean_key or not clean_val:
            raise ValueError("Memory key and value must be non-empty.")

        now = _utc_now()
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO memories (category, key, value, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(category, key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (clean_cat, clean_key, clean_val, now, now),
            )
            row = conn.execute(
                "SELECT id, category, key, value, created_at, updated_at FROM memories WHERE category = ? AND key = ?",
                (clean_cat, clean_key),
            ).fetchone()
        return dict(row)

    def list_memories(self, category: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            if category:
                rows = conn.execute(
                    """
                    SELECT id, category, key, value, created_at, updated_at
                    FROM memories
                    WHERE category = ?
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ?
                    """,
                    (category.strip().lower(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, category, key, value, created_at, updated_at
                    FROM memories
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        clean_q = query.strip()
        if not clean_q:
            return self.list_memories(limit=limit)

        tokens = re.findall(r"[A-Za-z0-9_]+", clean_q)[:8]
        with self.db.session() as conn:
            if tokens:
                match_expr = " OR ".join(f'"{tok}"*' for tok in tokens)
                try:
                    fts_rows = conn.execute(
                        """
                        SELECT m.id, m.category, m.key, m.value, m.created_at, m.updated_at
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.rowid
                        WHERE memories_fts MATCH ?
                        ORDER BY bm25(memories_fts), m.updated_at DESC
                        LIMIT ?
                        """,
                        (match_expr, limit),
                    ).fetchall()
                    if fts_rows:
                        return [dict(r) for r in fts_rows]
                except sqlite3.OperationalError:
                    pass

            pattern = f"%{clean_q}%"
            rows = conn.execute(
                """
                SELECT id, category, key, value, created_at, updated_at
                FROM memories
                WHERE key LIKE ? OR value LIKE ? OR category LIKE ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (pattern, pattern, pattern, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete(self, memory_id: int) -> bool:
        with self.db.session() as conn:
            cursor = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            return cursor.rowcount > 0

    def format_for_prompt(self, limit: int = 12) -> str:
        """Render a compact bullet list suitable for a 2048-token context window."""
        items = self.list_memories(limit=limit)
        if not items:
            return "None saved yet."
        return "\n".join(
            f"- [{m['category']}] {m['key']}: {m['value']}"
            for m in items
        )
