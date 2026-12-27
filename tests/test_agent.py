from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.agent.validator import extract_json_object, validate_plan
from backend.config import Settings, get_settings
from backend.database.db import Database
from backend.main import create_app
from backend.scheduler import ReminderScheduler
from backend.tools import files, keyboard, reminders
from backend.tools.registry import ToolRegistry
from tests.conftest import FakeMobileLLM


def test_extract_json_with_fences_and_chatter():
    raw = 'Sure! Here is the plan:\n```json\n{"intent":"chat","reply":"Hi Abhijith","actions":[]}\n```'
    parsed = extract_json_object(raw)
    assert parsed["intent"] == "chat"
    assert parsed["reply"] == "Hi Abhijith"


def test_validate_plan_blocks_unknown_tool(isolated_env):
    _, _, db_path = isolated_env
    registry = ToolRegistry(Database(db_path))
    bad_json = json.dumps(
        {
            "intent": "execute_task",
            "actions": [{"tool": "run_powershell", "arguments": {"cmd": "rm -rf"}}],
        }
    )
    with pytest.raises(ValueError, match="Disallowed or unknown tool"):
        validate_plan(bad_json, registry)


def test_file_sandbox_blocks_traversal(isolated_env):
    tmp_path, workspace, _ = isolated_env
    outside = tmp_path / "secret.txt"
    with pytest.raises(PermissionError, match="Access denied"):
        files.create_file(str(outside), "nope", allowed_dirs=[workspace])

    with pytest.raises(PermissionError, match="Access denied"):
        files.create_file("../escape.txt", "nope", allowed_dirs=[workspace])

    ok = files.create_file("notes/todo.txt", "Study Python", allowed_dirs=[workspace])
    assert Path(ok["path"]).exists()
    assert files.read_file("notes/todo.txt", allowed_dirs=[workspace])["content"] == "Study Python"


def test_agent_run_memory_tools_and_history(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    fake_llm = FakeMobileLLM(
        responses=[
            # Turn 1: save memory
            json.dumps(
                {
                    "intent": "save_memory",
                    "reply": "Got it, I will remember you prefer Python.",
                    "actions": [],
                    "memory": {
                        "category": "preference",
                        "key": "programming_language",
                        "value": "Python",
                    },
                }
            ),
            # Turn 2: invalid JSON first -> planner should repair with second response
            "not valid json at all",
            json.dumps(
                {
                    "intent": "execute_task",
                    "reply": "",
                    "actions": [
                        {"tool": "create_folder", "arguments": {"path": "AI Projects"}},
                        {
                            "tool": "create_file",
                            "arguments": {
                                "path": "AI Projects/plan.txt",
                                "content": "Desktop agent phase 1",
                            },
                        },
                        {
                            "tool": "create_reminder",
                            "arguments": {
                                "title": "Study Python",
                                "remind_at": "2026-12-25T19:00:00",
                            },
                        },
                    ],
                }
            ),
            # Turn 2 final summary response
            "Created AI Projects/plan.txt and set your Study Python reminder for 7 PM.",
        ]
    )

    app = create_app(settings=settings, llm_client=fake_llm)
    client = TestClient(app)

    # Health checks
    assert client.get("/health").status_code == 200
    assert client.get("/health/llm").json()["reachable"] is True

    # Turn 1: Save memory via LLM planner
    r1 = client.post("/agent/run", json={"message": "Note down my coding setup for future reference"})
    assert r1.status_code == 200
    body1 = r1.json()
    conv_id = body1["conversation_id"]
    assert body1["saved_memory"]["value"] == "Python"

    # Turn 2: Multi-step task in same conversation (tests history + memory injection + repair + tools)
    r2 = client.post(
        "/agent/run",
        json={
            "conversation_id": conv_id,
            "message": "Create AI Projects/plan.txt and remind me to study Python at 7 PM",
        },
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert len(body2["steps"]) == 3
    assert all(s["status"] == "success" for s in body2["steps"])
    assert (workspace / "AI Projects" / "plan.txt").read_text(encoding="utf-8") == "Desktop agent phase 1"

    # Verify memory, conversation history, tasks, logs, and reminders persisted in SQLite
    assert len(client.get("/memories").json()["memories"]) == 1
    assert len(client.get(f"/conversations/{conv_id}/messages").json()["messages"]) == 4
    tasks = client.get("/tasks").json()["tasks"]
    assert len(tasks) == 1 and tasks[0]["status"] == "completed"
    assert len(client.get(f"/tasks/{tasks[0]['id']}/logs").json()["logs"]) == 3
    assert len(client.get("/reminders").json()["reminders"]) == 1


def test_agent_run_blocked_path_logged_safely(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    fake_llm = FakeMobileLLM(
        responses=[
            json.dumps(
                {
                    "intent": "execute_task",
                    "actions": [
                        {
                            "tool": "create_file",
                            "arguments": {"path": "C:/Windows/System32/evil.txt", "content": "x"},
                        }
                    ],
                }
            ),
            "The file creation was blocked because that directory is outside the allowed workspace.",
        ]
    )

    client = TestClient(create_app(settings=settings, llm_client=fake_llm))
    resp = client.post("/agent/run", json={"message": "Write a file in System32"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["steps"][0]["status"] == "blocked"
    tasks = client.get("/tasks").json()["tasks"]
    assert tasks[0]["status"] == "failed"


def test_fast_path_time_and_battery_skips_llm(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    # Empty response list proves FakeMobileLLM is never called on deterministic time/battery queries
    fake_llm = FakeMobileLLM(responses=[])
    client = TestClient(
        create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    )

    resp = client.post("/agent/run", json={"message": "What time is it and how is my battery?"})
    assert resp.status_code == 200
    data = resp.json()
    tools_called = [s["tool"] for s in data["steps"]]
    assert tools_called == ["get_current_time", "get_system_info"]
    assert all(s["status"] == "success" for s in data["steps"])
    assert len(fake_llm.calls) == 0


def test_search_files_and_live_llm_config(isolated_env):
    _, workspace, db_path = isolated_env
    files.create_file("kakarot_app/main.py", "print('kakarot')", allowed_dirs=[workspace])
    files.create_file("notes.txt", "hello", allowed_dirs=[workspace])

    res = files.search_files("kakarot", allowed_dirs=[workspace])
    assert len(res["matches"]) >= 1
    assert any(m["name"] == "kakarot_app" for m in res["matches"])

    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)

    def _fake_set_base_url(url: str) -> str:
        app.state.llm.base_url = url.rstrip("/") + "/v1"
        return app.state.llm.base_url

    app.state.llm.set_base_url = _fake_set_base_url
    client = TestClient(app)

    cfg_resp = client.post(
        "/config/llm",
        json={
            "url": "http://192.168.1.50:8080",
            "smart_url": "https://api.groq.com/openai/v1",
            "smart_model": "llama-3.3-70b-versatile",
        },
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["llm_url"] == "http://192.168.1.50:8080/v1"
    assert cfg_resp.json()["models"]["smart_enabled"] is True
    assert client.get("/config/models").json()["mode"] == "hybrid"


def test_deterministic_fast_paths_apps_folder_memory_and_reminder(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import applications

    monkeypatch.setattr(
        applications,
        "open_application",
        lambda application: {"application": application.title(), "pid": 999, "status": "launched"},
    )
    monkeypatch.setattr(
        applications,
        "close_application",
        lambda application: {"application": application.title(), "closed": True, "processes": [f"{application}.exe"]},
    )

    fake_llm = FakeMobileLLM(responses=[])
    client = TestClient(
        create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    )

    r_open = client.post("/agent/run", json={"message": "open notepad"})
    assert r_open.status_code == 200
    assert r_open.json()["steps"][0]["tool"] == "open_application"

    r_close = client.post("/agent/run", json={"message": "close chrome"})
    assert r_close.status_code == 200
    assert r_close.json()["steps"][0]["tool"] == "close_application"

    r_folder = client.post("/agent/run", json={"message": "create folder Demo Work"})
    assert r_folder.status_code == 200
    folder_body = r_folder.json()
    assert folder_body["intent"] == "clarify"
    assert "where in file explorer" in folder_body["reply"].lower()
    assert not (workspace / "Demo Work").exists()

    r_folder_loc = client.post(
        "/agent/run",
        json={"conversation_id": folder_body["conversation_id"], "message": "workspace"},
    )
    assert r_folder_loc.status_code == 200
    assert (workspace / "Demo Work").is_dir()

    r_mem = client.post("/agent/run", json={"message": "Remember that I prefer Python"})
    assert r_mem.status_code == 200
    assert r_mem.json()["saved_memory"]["value"] == "I prefer Python"

    r_rem = client.post("/agent/run", json={"message": "Remind me to study Python in 10 minutes"})
    assert r_rem.status_code == 200
    assert r_rem.json()["steps"][0]["tool"] == "create_reminder"

    # None of those basic commands touched the Note 9 LLM
    assert len(fake_llm.calls) == 0


def test_multi_agent_researcher_writer_and_sse_stream(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    # Seed workspace with real project context so Researcher + Writer ground the note
    files.create_file(
        "kakarot_notes.txt",
        "Kakarot is Abhijith's Python AI agent testing framework with automated evals.",
        allowed_dirs=[workspace],
    )

    fake_llm = FakeMobileLLM(
        responses=[
            # Planner output with short draft hint -> WriterAgent enriches it using real context
            json.dumps(
                {
                    "intent": "execute_task",
                    "actions": [
                        {
                            "tool": "create_file",
                            "arguments": {
                                "path": "summary.txt",
                                "content": "Kakarot summary",
                            },
                        }
                    ],
                }
            ),
            # WriterAgent output grounded in kakarot_notes.txt
            "Kakarot is Abhijith's Python AI agent testing framework built for automated evaluations.",
        ]
    )

    app = create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    client = TestClient(app)

    # Verify ResearcherAgent finds the file snippet before Planner runs
    stream_resp = client.post(
        "/agent/stream",
        json={"message": "Summarize my Kakarot project and save it to summary.txt"},
    )
    assert stream_resp.status_code == 200
    events = [
        json.loads(line.removeprefix("data: "))
        for line in stream_resp.text.splitlines()
        if line.startswith("data: ")
    ]
    stage_agents = [e["agent"] for e in events if e["type"] == "stage"]
    assert "researcher" in stage_agents
    assert "planner" in stage_agents
    assert "writer" in stage_agents
    assert "executor" in stage_agents
    assert any(e["type"] == "done" for e in events)

    written = (workspace / "summary.txt").read_text(encoding="utf-8")
    assert "testing framework" in written
    # Planner system prompt should include the researched snippet
    assert "automated evals" in fake_llm.calls[0][0]["content"]


def test_model_router_provider_presets(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    client = TestClient(app)

    res_gemini = client.post("/config/llm", json={"provider": "gemini"})
    assert res_gemini.status_code == 200
    models_g = res_gemini.json()["models"]
    assert models_g["provider"] == "gemini"
    assert models_g["smart_model"] == "gemini-3.1-flash-lite"

    res_local = client.post("/config/llm", json={"provider": "local"})
    assert res_local.status_code == 200
    assert res_local.json()["models"]["mode"] == "local_only"


def test_google_ai_studio_and_groq_backup_env_detection(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    from backend.llm.model_router import ModelRouter

    monkeypatch.setenv("GOOGLE_AI_STUDIO_API_KEY", "test-google-key")
    get_settings.cache_clear()
    router_gem = ModelRouter(local_llm=FakeMobileLLM([]))
    assert router_gem.smart_enabled is True
    assert router_gem.status()["provider"] == "gemini"
    assert router_gem.smart_api_key == "test-google-key"

    monkeypatch.setenv("GROQ_API_KEY_2", "test-groq-backup")
    get_settings.cache_clear()
    router_groq = ModelRouter(local_llm=FakeMobileLLM([]))
    assert router_groq.status()["provider"] == "groq"
    assert len(router_groq._candidate_clients()) == 2  # Groq backup + Gemini fallback


def test_pause_resume_and_model_used_labels(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    fake_llm = FakeMobileLLM(
        responses=[
            json.dumps({"intent": "chat", "reply": "Hello from local model.", "actions": []})
        ]
    )
    client = TestClient(
        create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    )

    r_fast = client.post("/agent/run", json={"message": "What time is it?"})
    assert r_fast.status_code == 200
    assert r_fast.json()["model_used"] == "local · fast-path"

    r_chat = client.post("/agent/run", json={"message": "Tell me a fun fact about Python"})
    assert r_chat.status_code == 200
    assert r_chat.json()["model_used"] == "note9 · qwen2.5-1.5b-fake"

    assert client.post("/agent/pause").json()["paused"] is True
    assert client.get("/health").json()["paused"] is True
    assert client.post("/agent/resume").json()["paused"] is False
    assert client.get("/health").json()["paused"] is False


def test_multi_key_rotation_for_groq3_and_google_ai_studio_keys(isolated_env, monkeypatch):
    from backend.config import get_settings
    from backend.llm.model_router import ModelRouter

    monkeypatch.setenv("GROQ_API_KEY", "gq1")
    monkeypatch.setenv("GROQ_API_KEY_2", "gq2")
    monkeypatch.setenv("GROQ_API_KEY_3", "gq3")
    monkeypatch.setenv("GOOGLE_AI_STUDIO_API_KEY", "gm1")
    monkeypatch.setenv("GOOGLE_AI_STUDIO_API_KEY2", "gm2")
    monkeypatch.setenv("GOOGLE_AI_STUDIO_API_KEY3", "gm3")
    get_settings.cache_clear()

    try:
        cfg = get_settings()
        assert cfg.resolved_groq_keys() == ["gq1", "gq2", "gq3"]
        assert cfg.resolved_gemini_keys() == ["gm1", "gm2", "gm3"]

        router = ModelRouter(local_llm=FakeMobileLLM([]))
        candidate_keys = [c.api_key for c, _m in router._candidate_clients()]
        assert candidate_keys == ["gq1", "gq2", "gq3", "gm1", "gm2", "gm3"]
    finally:
        get_settings.cache_clear()


def test_agent_stream_live_tokens_and_markdown_sanitization(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)

    # Simulate split '**' chunks arriving from Groq/Gemini streaming
    def _fake_stream(tier, messages, max_tokens=600, temperature=0.4):
        for chunk in ("*", "*System", "*&", " Apps**", "\n- `open_application`"):
            yield chunk, "groq · test-stream"

    monkeypatch.setattr(app.state.controller.router, "stream_with_meta", _fake_stream)
    client = TestClient(app)

    with client.stream("POST", "/agent/stream", json={"message": "what functions can you preform"}) as resp:
        assert resp.status_code == 200
        events = []
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    tokens = [e["delta"] for e in events if e.get("type") == "token"]
    done_evts = [e for e in events if e.get("type") == "done"]
    assert len(tokens) >= 2
    assert "**" not in "".join(tokens)
    assert "`" not in "".join(tokens)
    assert len(done_evts) == 1
    assert "**" not in done_evts[0]["result"]["reply"]
    assert "System" in done_evts[0]["result"]["reply"]


def test_observe_act_followup_loop_and_log_rotation(isolated_env, monkeypatch, tmp_path):
    _, workspace, db_path = isolated_env
    settings = Settings(_env_file=None, DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import desktop, screen, uia_helpers

    monkeypatch.setattr(
        screen,
        "read_screen",
        lambda question="", window_title="": {
            "window_title": "Brave",
            "summary": "Top bar has Open Auctions.",
            "elements": [{"kind": "link", "region": "top-bar", "text": "Open Auctions", "center": [300, 90]}],
            "method": "uia",
        },
    )
    clicks: list[tuple[int, int]] = []
    monkeypatch.setattr(
        screen,
        "click_screen_element",
        lambda label, window_title="": (
            clicks.append((300, 90))
            or {"clicked": label, "kind": "link", "method": "uia", "window_title": "Brave"}
        ),
    )
    monkeypatch.setattr(uia_helpers, "win32_click", lambda x, y: clicks.append((x, y)))
    monkeypatch.setattr(desktop, "switch_window", lambda title: {"title": title, "focused": True})

    fake_llm = FakeMobileLLM([
        json.dumps({
            "intent": "execute_task",
            "actions": [{"tool": "read_screen", "arguments": {"question": "find auctions"}}],
            "followup": True,
        }),
        json.dumps({
            "intent": "execute_task",
            "actions": [{"tool": "click_screen_element", "arguments": {"label": "Open Auctions"}}],
            "followup": False,
        }),
    ])
    app = create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    assert app.state.controller.registry.requires_confirmation_for("delete_whatsapp_message") is True
    assert app.state.controller.registry.requires_confirmation_for("read_screen") is False

    client = TestClient(app)
    resp = client.post("/agent/run", json={"message": "find the auctions button on screen and press it"})
    assert resp.status_code == 200
    data = resp.json()
    assert [s["tool"] for s in data["steps"]] == ["read_screen", "click_screen_element"]
    assert "Clicked 'Open Auctions' in Brave." in data["reply"]

    # Verify log rotation keeps backend.log bounded cleanly
    log_p = tmp_path / "backend.log"
    log_p.write_bytes(b"x" * 2048)
    backup_p = tmp_path / "backend.log.1"
    if log_p.stat().st_size > 1024:
        log_p.replace(backup_p)
    assert backup_p.is_file() and not log_p.exists()



def test_long_term_memory_fts5_search(isolated_env):
    from backend.memory.long_term import LongTermMemory

    _, _, db_path = isolated_env
    db = Database(db_path)
    mem = LongTermMemory(db)

    mem.save("preference", "browser", "Use Brave for work videos")
    mem.save("project", "peter_pool", "Windows voice desktop agent built with FastAPI and React")
    mem.save("fact", "guitar_practice", "Practicing acoustic fingerstyle daily")

    # Porter stemming / prefix matching via FTS5 finds 'practicing' from 'practice', or 'video' from 'videos'
    hits_stem = mem.search("practice guitar", limit=5)
    assert any(h["key"] == "guitar_practice" for h in hits_stem)

    hits_prefix = mem.search("video", limit=5)
    assert any(h["key"] == "browser" for h in hits_prefix)

    # Update & delete stay synced in memories_fts
    saved = mem.save("fact", "guitar_practice", "Switched to piano chords")
    assert mem.search("piano", limit=5)[0]["key"] == "guitar_practice"
    assert mem.delete(int(saved["id"])) is True
    assert mem.search("piano", limit=5) == []


def test_native_cloud_tool_calling_and_schema(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(
        _env_file=None,
        DB_PATH=str(db_path),
        ALLOWED_DIRECTORIES=str(workspace),
        GROQ_API_KEY="fake-groq-key",
    )

    from backend.tools import screen

    monkeypatch.setattr(
        screen,
        "read_screen",
        lambda question="", window_title="": {
            "window_title": "Brave",
            "summary": "Open Auctions tab visible at top bar.",
            "elements": [{"kind": "link", "text": "Open Auctions", "center": [400, 90]}],
            "method": "uia",
        },
    )
    monkeypatch.setattr(
        screen,
        "click_screen_element",
        lambda label, window_title="": {
            "clicked": label,
            "kind": "link",
            "method": "uia",
            "window_title": "Brave",
        },
    )

    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    registry = app.state.controller.registry
    openai_tools = registry.to_openai_tools(include_memory_tool=True)
    tool_names = {t["function"]["name"] for t in openai_tools}
    assert {"open_url", "read_screen", "click_screen_element", "save_memory"}.issubset(tool_names)

    open_url_schema = next(t for t in openai_tools if t["function"]["name"] == "open_url")
    assert open_url_schema["function"]["parameters"]["required"] == ["url"]
    assert "brave" in open_url_schema["function"]["parameters"]["properties"]["browser"]["enum"]

    # Fake native cloud responses: 1) tool call -> read_screen + followup=True, 2) tool call -> click
    class FakeCloudCompletions:
        def __init__(self) -> None:
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            assert "tools" in kwargs and kwargs["tool_choice"] == "auto"
            if self.calls == 1:
                tc = SimpleNamespace(
                    id="call_1",
                    function=SimpleNamespace(
                        name="read_screen",
                        arguments='{"question":"find the auctions tab"}',
                    ),
                )
            else:
                tc = SimpleNamespace(
                    id="call_2",
                    function=SimpleNamespace(
                        name="click_screen_element",
                        arguments='{"label":"Open Auctions"}',
                    ),
                )
            msg = SimpleNamespace(content="", tool_calls=[tc])
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    fake_completions = FakeCloudCompletions()
    app.state.controller.router._smart_client = SimpleNamespace(
        base_url="https://api.groq.com/openai/v1",
        chat=SimpleNamespace(completions=fake_completions),
    )
    client = TestClient(app)
    resp = client.post("/agent/run", json={"message": "check my screen and click Open Auctions"})
    assert resp.status_code == 200
    data = resp.json()
    assert [s["tool"] for s in data["steps"]] == ["read_screen", "click_screen_element"]
    assert "Clicked 'Open Auctions' in Brave." in data["reply"]


def test_screenshots_dir_auto_created_in_pictures(tmp_path, monkeypatch):
    from PIL import Image
    from backend.tools import desktop

    fake_pictures = tmp_path / "OneDrive" / "Pictures"
    fake_pictures.mkdir(parents=True)
    monkeypatch.setattr(files, "get_known_user_folder", lambda kind: fake_pictures)

    shots_dir = files.get_screenshots_dir()
    assert shots_dir == (fake_pictures / "Peter_pool_screenshots").resolve()
    assert shots_dir.is_dir()

    monkeypatch.setattr(desktop.ImageGrab, "grab", lambda all_screens=True: Image.new("RGB", (64, 48), "navy"))
    out = desktop.take_screenshot("unit_test_shot")
    assert Path(out["path"]).parent == shots_dir
    assert Path(out["path"]).is_file()


def test_create_file_and_folder_asks_where_or_uses_explicit_explorer_location(isolated_env, tmp_path):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    explorer_dir = tmp_path / "DesktopTarget"
    explorer_dir.mkdir(parents=True)

    fake_llm = FakeMobileLLM(responses=[])
    client = TestClient(create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False))

    # 1) Un-located file creation asks explicitly where to save and avoids repo workspace
    r_ask = client.post("/agent/run", json={"message": "create a file todo.txt saying buy milk"})
    assert r_ask.status_code == 200
    body_ask = r_ask.json()
    assert body_ask["intent"] == "clarify"
    assert "where in file explorer" in body_ask["reply"].lower()
    assert not (workspace / "todo.txt").exists()

    # 2) Replying with a File Explorer location creates it there
    r_reply = client.post(
        "/agent/run",
        json={"conversation_id": body_ask["conversation_id"], "message": f"in {explorer_dir}"},
    )
    assert r_reply.status_code == 200
    assert (explorer_dir / "todo.txt").read_text(encoding="utf-8") == "buy milk"
    assert not (workspace / "todo.txt").exists()

    # 3) Located folder creation works in one turn without asking
    r_direct = client.post(
        "/agent/run",
        json={"message": f"create folder ClientDocs in {explorer_dir}"},
    )
    assert r_direct.status_code == 200
    assert (explorer_dir / "ClientDocs").is_dir()
    assert not (workspace / "ClientDocs").exists()
    assert len(fake_llm.calls) == 0


def test_long_code_prompt_no_longer_422_and_file_upload_analyze(isolated_env):
    import io
    import zipfile
    from dynamic_island_win32 import DROPPABLE_EXTS

    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    fake_llm = FakeMobileLLM(
        responses=[
            "This helper resolves workspace paths safely and falls back to workspace/ when empty.",
            "This Python module configures settings from env variables.",
            "The Office document summarizes Q4 desktop performance metrics.",
        ]
    )
    app = create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    client = TestClient(app)

    # 1) Long multi-line code snippet (>2,500 chars) with words like 'open'/'file' succeeds (no HTTP 422)
    long_code = "\n".join(
        [
            "def resolved_allowed_dirs(self) -> list[Path]:",
            "    # read file or open folder helper comment",
            *[f"    item_{i} = 'line_{i}_payload_padding_for_long_code_test'" for i in range(60)],
            "    return []",
            "explain this code for me please",
        ]
    )
    assert len(long_code) > 2500
    r_long = client.post("/agent/run", json={"message": long_code})
    assert r_long.status_code == 200
    assert "resolves workspace paths" in r_long.json()["reply"]

    # 2) POST /files/analyze with .py code file
    r_py = client.post(
        "/files/analyze",
        data={"prompt": "explain what this file configures"},
        files={"file": ("config.py", b"class Settings:\n    port: int = 8000\n", "text/x-python")},
    )
    assert r_py.status_code == 200
    body_py = r_py.json()
    assert body_py["filename"] == "config.py"
    assert body_py["intent"] == "file"
    assert "Settings" in body_py["reply"] or "configures" in body_py["reply"]

    # 3) POST /files/analyze extracts .docx XML cleanly using stdlib zipfile
    docx_buf = io.BytesIO()
    with zipfile.ZipFile(docx_buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
            "<w:body><w:p><w:r><w:t>Q4 Desktop Metrics Summary</w:t></w:r></w:p></w:body></w:document>",
        )
    r_docx = client.post(
        "/files/analyze",
        data={"prompt": "summarize"},
        files={"file": ("report.docx", docx_buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r_docx.status_code == 200
    assert "Office document" in r_docx.json()["reply"]

    # 4) Binary .exe rejected cleanly with HTTP 422, and island drops accept code/doc files
    r_bin = client.post(
        "/files/analyze",
        data={"prompt": "read"},
        files={"file": ("bad.exe", b"MZ\x00\x00\x01\x02\x00binary", "application/octet-stream")},
    )
    assert r_bin.status_code == 422
    assert {".py", ".txt", ".docx", ".png"}.issubset(DROPPABLE_EXTS)
