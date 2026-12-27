from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent.validator import extract_json_object, validate_plan
from backend.config import Settings, get_settings
from backend.database.db import Database
from backend.main import create_app
from backend.scheduler import ReminderScheduler
from backend.tools import files, keyboard, reminders
from backend.tools.registry import ToolRegistry


class FakeMobileLLM:
    """Deterministic stand-in for the Note 9 llama.cpp server."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []
        self.base_url = "http://fake-phone:8080/v1"
        self.model = "qwen2.5-1.5b-fake"

    def complete(self, messages, max_tokens=256, temperature=0.1, json_mode=False) -> str:
        self.calls.append(messages)
        if not self._responses:
            raise AssertionError("FakeMobileLLM ran out of scripted responses")
        return self._responses.pop(0)

    def stream(self, messages, max_tokens=300, temperature=0.7):
        yield "hello "
        yield "world"

    def check_health(self, timeout: float = 3.0):
        return {"reachable": True, "url": self.base_url, "status_code": 200}


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "test_agent.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("ALLOWED_DIRECTORIES", str(workspace))
    for key in (
        "SMART_LLM_URL",
        "SMART_LLM_MODEL",
        "SMART_LLM_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_AI_STUDIO_API_KEY",
        "GOOGLE_AI_STUDIO_API_KEY2",
        "GOOGLE_AI_STUDIO_API_KEY3",
        "GOOGLE_AI_STUDIO_API_KEY_2",
        "GOOGLE_AI_STUDIO_API_KEY_3",
        "GROQ_API_KEY",
        "GROQ_API_KEY_2",
        "GROQ_API_KEY_3",
    ):
        monkeypatch.setenv(key, "")
    get_settings.cache_clear()
    yield tmp_path, workspace, db_path
    get_settings.cache_clear()
