from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from backend.agent.validator import ActionCall, extract_json_object
from backend.config import get_settings
from backend.llm.model_router import ModelRouter
from backend.memory.long_term import LongTermMemory
from backend.tools import files


_STOPWORDS = {
    "open", "close", "write", "create", "save", "notepad", "chrome", "vscode",
    "folder", "file", "about", "short", "summary", "quick", "note", "project",
    "please", "remind", "tomorrow", "morning", "today", "what", "when", "where",
    "this", "that", "with", "from", "into", "your", "have", "make", "find",
}


class ResearcherAgent:
    """Gathers relevant SQLite memories and workspace file snippets before planning/writing."""

    def __init__(self, long_term_memory: LongTermMemory) -> None:
        self.long_term_memory = long_term_memory

    def gather(self, user_message: str) -> dict[str, Any]:
        tokens = [
            tok
            for tok in re.findall(r"[A-Za-z0-9_-]{4,}", user_message)
            if tok.lower() not in _STOPWORDS
        ]

        matched_memories: list[dict[str, Any]] = []
        seen_mem_ids: set[int] = set()
        for tok in tokens[:5]:
            for item in self.long_term_memory.search(tok, limit=4):
                if item["id"] not in seen_mem_ids:
                    seen_mem_ids.add(item["id"])
                    matched_memories.append(item)

        if not matched_memories:
            matched_memories = self.long_term_memory.list_memories(limit=6)

        matched_files: list[dict[str, str]] = []
        allowed_dirs = get_settings().resolved_allowed_dirs()
        seen_paths: set[str] = set()
        for tok in tokens[:3]:
            try:
                res = files.search_files(tok, path=".", allowed_dirs=allowed_dirs)
            except Exception:
                continue
            for m in res.get("matches", [])[:2]:
                p_str = m["path"]
                if p_str in seen_paths or m["type"] != "file":
                    continue
                seen_paths.add(p_str)
                try:
                    content = Path(p_str).read_text(encoding="utf-8", errors="replace")[:400]
                except OSError:
                    content = ""
                matched_files.append({"name": m["name"], "path": p_str, "snippet": content})
                if len(matched_files) >= 2:
                    break

        return {
            "keywords": tokens[:5],
            "memories": matched_memories[:8],
            "files": matched_files,
        }

    def format_context(self, findings: dict[str, Any]) -> str:
        lines: list[str] = []
        for m in findings.get("memories", []):
            lines.append(f"- [{m['category']}] {m['key']}: {m['value']}")
        for f in findings.get("files", []):
            snippet = f.get("snippet", "").replace("\n", " ").strip()
            lines.append(f"- [file:{f['name']}] {snippet[:220]}")
        return "\n".join(lines) if lines else "None."


class WriterAgent:
    """Enriches note/file content when the user asks to compose or summarize, grounded in research."""

    def __init__(self, router: ModelRouter) -> None:
        self.router = router

    def should_compose(self, user_message: str, action: ActionCall) -> bool:
        if action.tool not in ("type_text", "create_file", "write_file"):
            return False
        lower = user_message.lower()
        compose_intent = bool(
            re.search(r"\b(summary|summarize|explain|draft|write\s+(?:a\s+)?(?:short|quick)?\s*note\s+about|describe)\b", lower)
        )
        if not compose_intent:
            return False
        key = "text" if action.tool == "type_text" else "content"
        existing = str(action.arguments.get(key, "")).strip()
        # Only invoke WriterAgent when smart tier is active OR planner left placeholder/thin text
        return self.router.smart_enabled or len(existing) < 55

    def compose_for_action(
        self,
        user_message: str,
        action: ActionCall,
        context_text: str,
    ) -> ActionCall:
        if not self.should_compose(user_message, action):
            return action

        key = "text" if action.tool == "type_text" else "content"
        draft = str(action.arguments.get(key, "")).strip()
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a concise technical writer. Write clear, grounded text (2-5 sentences) "
                    "for the user's note or file. Use the provided project/memory context when available; "
                    "never invent fake lore or unrelated facts. Output ONLY the note text."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Request: {user_message}\n"
                    f"Draft hint: {draft or 'None'}\n"
                    f"Relevant context:\n{context_text}"
                ),
            },
        ]
        try:
            composed = self.router.complete(
                tier="smart",
                messages=messages,
                max_tokens=220,
                temperature=0.3,
                json_mode=False,
            )
            if composed:
                new_args = dict(action.arguments)
                new_args[key] = composed.strip()
                return ActionCall(tool=action.tool, arguments=new_args)
        except Exception:
            pass
        return action


class MemoryExtractor:
    """Extracts durable preferences/projects in the background without blocking the response."""

    def __init__(self, router: ModelRouter, long_term_memory: LongTermMemory) -> None:
        self.router = router
        self.long_term_memory = long_term_memory

    def extract_sync(self, user_message: str) -> dict[str, Any] | None:
        # Lightweight deterministic pattern extraction (zero LLM cost)
        patterns = [
            (r"\bmy\s+name\s+is\s+([A-Za-z][A-Za-z\s]{1,30})", "fact", "user_name"),
            (r"\bi\s+(?:use|prefer)\s+(vs\s*code|python|typescript|react|fastapi|notepad)\b", "preference", "preferred_tool"),
            (r"\bi\s+am\s+(?:working\s+on|building)\s+(.{3,80})", "project", "current_project"),
        ]
        for pattern, category, key in patterns:
            m = re.search(pattern, user_message, flags=re.IGNORECASE)
            if m:
                val = m.group(1).strip(" .!?,")
                if val:
                    return self.long_term_memory.save(category, key, val)

        # If Smart LLM tier is enabled, optionally extract durable memory via LLM
        if not self.router.smart_enabled:
            return None
        try:
            raw = self.router.complete(
                tier="smart",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            'Extract ONE durable user preference, project, or fact from the message if present. '
                            'Never save transient actions, opened apps, or keys like last_action or current_action. '
                            'Reply JSON: {"save":false} or {"save":true,"category":"preference|project|fact","key":"short_key","value":"short_value"}.'
                        ),
                    },
                    {"role": "user", "content": user_message},
                ],
                max_tokens=100,
                temperature=0.0,
                json_mode=True,
            )
            parsed = extract_json_object(raw)
            key_clean = str(parsed.get("key") or "").strip().lower()
            if (
                parsed.get("save")
                and key_clean
                and key_clean not in ("last_action", "last_command", "current_action", "action")
                and parsed.get("value")
            ):
                return self.long_term_memory.save(
                    category=str(parsed.get("category", "fact")),
                    key=str(parsed["key"]),
                    value=str(parsed["value"]),
                )
        except Exception:
            pass
        return None

    def extract_async(self, user_message: str) -> None:
        threading.Thread(
            target=self.extract_sync,
            args=(user_message,),
            name="memory-extractor",
            daemon=True,
        ).start()
