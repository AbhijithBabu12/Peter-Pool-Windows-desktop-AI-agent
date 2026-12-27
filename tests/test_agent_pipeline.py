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


def test_reminder_parsing_and_scheduler(isolated_env):
    _, _, db_path = isolated_env
    db = Database(db_path)

    ref = datetime(2026, 12, 25, 13, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert reminders.parse_remind_at("7 PM", now=ref) == "2026-12-25T19:00:00+05:30"
    assert reminders.parse_remind_at("tomorrow morning", now=ref) == "2026-12-26T09:00:00+05:30"
    assert reminders.parse_remind_at("in 15 minutes", now=ref) == "2026-12-25T13:15:00+05:30"

    past_iso = (datetime.now().astimezone() - timedelta(minutes=2)).isoformat(timespec="seconds")
    future_iso = (datetime.now().astimezone() + timedelta(hours=2)).isoformat(timespec="seconds")

    due_item = reminders.create_reminder(db, "Drink water", past_iso)
    future_item = reminders.create_reminder(db, "Evening review", future_iso)

    sent: list[tuple[str, str]] = []
    scheduler = ReminderScheduler(
        db=db,
        notifier=lambda title, body: (sent.append((title, body)) or {"delivered": True}),
    )
    triggered = scheduler.check_once()
    assert len(triggered) == 1
    assert triggered[0]["id"] == due_item["id"]
    assert sent == [("Desktop Agent Reminder", "Drink water")]

    remaining = reminders.list_reminders(db, status="pending")["reminders"]
    assert [r["id"] for r in remaining] == [future_item["id"]]


def test_keyboard_validation_blocks_unsafe_input():
    with pytest.raises(ValueError, match="not allowed"):
        keyboard.press_hotkey("win+r")
    with pytest.raises(ValueError, match="not allowed"):
        keyboard.press_hotkey("alt+f4")
    with pytest.raises(ValueError, match="empty"):
        keyboard.type_text("")
    with pytest.raises(ValueError, match="maximum length"):
        keyboard.type_text("a" * (keyboard.MAX_TYPE_CHARS + 1))


def test_reminder_endpoints(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    client = TestClient(
        create_app(
            settings=settings,
            llm_client=FakeMobileLLM([]),
            enable_scheduler=False,
        )
    )

    created = client.post(
        "/reminders",
        json={"title": "Review Kakarot", "remind_at": "tomorrow morning"},
    )
    assert created.status_code == 200
    rid = created.json()["reminder"]["id"]

    listed = client.get("/reminders", params={"status": "pending"}).json()["reminders"]
    assert len(listed) == 1 and listed[0]["id"] == rid

    deleted = client.delete(f"/reminders/{rid}")
    assert deleted.status_code == 200
    assert deleted.json()["cancelled"] is True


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


def test_notepad_open_then_type_forces_new_tab(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    captured: list[dict] = []

    from backend.tools import applications, keyboard

    monkeypatch.setattr(applications, "open_application", lambda application: {"application": "Notepad", "pid": 123, "status": "launched"})
    monkeypatch.setattr(
        keyboard,
        "type_text",
        lambda text, target_window=None, new_tab=False: (
            captured.append({"text": text, "target_window": target_window, "new_tab": new_tab})
            or {"typed_chars": len(text), "target_window": target_window, "new_tab": new_tab}
        ),
    )

    fake_llm = FakeMobileLLM(
        responses=[
            json.dumps(
                {
                    "intent": "execute_task",
                    "actions": [
                        {"tool": "open_application", "arguments": {"application": "notepad"}},
                        {"tool": "type_text", "arguments": {"text": "Kakarot project summary"}},
                    ],
                }
            )
        ]
    )

    client = TestClient(
        create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    )
    resp = client.post("/agent/run", json={"message": "Open Notepad and write about Kakarot"})
    assert resp.status_code == 200
    assert len(captured) == 1
    assert captured[0]["target_window"] == "Notepad"
    assert captured[0]["new_tab"] is True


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


def test_voice_transcribe_endpoint(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    app.state.transcriber.transcribe_wav_bytes = lambda data: f"heard {len(data)} bytes"
    client = TestClient(app)

    resp = client.post(
        "/voice/transcribe",
        files={"audio": ("test.wav", b"RIFF1234WAVE", "audio/wav")},
    )
    assert resp.status_code == 200
    assert resp.json()["text"] == "heard 12 bytes"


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


def test_expanded_apps_browser_desktop_spotify_whatsapp_fast_paths(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import app_actions, applications, browser, desktop

    # Built-in URI/Start Menu apps resolve cleanly; blocked admin binaries never resolve
    assert applications.resolve_app("spotify").uri == "spotify:"
    assert applications.resolve_app("whatsapp").uri == "whatsapp:"
    assert applications.resolve_app("settings").uri == "ms-settings:"
    assert "cmd.exe" in applications.BLOCKED_EXECUTABLES
    with pytest.raises(ValueError, match="not found"):
        applications.resolve_app("powershell.exe")

    # Unsafe URL schemes blocked
    with pytest.raises(ValueError, match="Only http:// and https://"):
        browser.open_url("javascript:alert(1)")
    with pytest.raises(ValueError, match="Only http:// and https://"):
        browser.open_url("file:///C:/Windows/win.ini")

    launched: list[tuple[str, object]] = []
    monkeypatch.setattr(applications, "open_application", lambda application: (launched.append(("open_app", application)) or {"application": application, "status": "launched"}))
    monkeypatch.setattr(browser, "open_url", lambda url: (launched.append(("open_url", url)) or {"url": url, "opened": True}))
    monkeypatch.setattr(browser, "web_search", lambda query, engine="google": (launched.append(("web_search", (engine, query))) or {"engine": engine, "query": query, "url": f"https://{engine}/{query}", "opened": True}))
    monkeypatch.setattr(desktop, "media_control", lambda action, steps=3: (launched.append(("media", action)) or {"action": action, "steps": steps}))
    monkeypatch.setattr(app_actions, "play_spotify", lambda query="": (launched.append(("spotify", query)) or {"application": "Spotify", "query": query}))
    monkeypatch.setattr(app_actions, "send_whatsapp_message", lambda contact, message, send=True: (launched.append(("whatsapp", (contact, message, send))) or {"application": "WhatsApp", "contact": contact, "message": message, "sent": send}))

    fake_llm = FakeMobileLLM(responses=[])
    client = TestClient(
        create_app(settings=settings, llm_client=fake_llm, enable_scheduler=False)
    )

    assert client.post("/agent/run", json={"message": "open spotify"}).status_code == 200
    assert client.post("/agent/run", json={"message": "play blinding lights on spotify"}).status_code == 200
    assert client.post("/agent/run", json={"message": "send whatsapp to Mom saying Running late"}).status_code == 200
    assert client.post("/agent/run", json={"message": "send message to arun saying hi in whatsapp"}).status_code == 200
    assert client.post("/agent/run", json={"message": "draft whatsapp to Alex saying See you at 5"}).status_code == 200
    assert client.post("/agent/run", json={"message": "pause music"}).status_code == 200
    assert client.post("/agent/run", json={"message": "play a music"}).status_code == 200
    assert client.post("/agent/run", json={"message": "volume up"}).status_code == 200
    assert client.post("/agent/run", json={"message": "search youtube for FastAPI tutorial"}).status_code == 200
    assert client.post("/agent/run", json={"message": "open github.com"}).status_code == 200

    assert ("open_app", "spotify") in launched
    assert ("spotify", "blinding lights") in launched
    assert ("whatsapp", ("Mom", "Running late", True)) in launched
    assert ("whatsapp", ("arun", "hi", True)) in launched
    assert ("whatsapp", ("Alex", "See you at 5", False)) in launched
    assert ("media", "play_pause") in launched
    assert ("media", "volume_up") in launched
    assert ("web_search", ("youtube", "FastAPI tutorial")) in launched
    assert ("open_url", "github.com") in launched
    assert len(fake_llm.calls) == 0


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


def test_session_active_app_memory_youtube_and_spotify(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import app_actions, applications, browser, desktop

    events: list[tuple] = []
    monkeypatch.setattr(browser, "open_url", lambda url: (events.append(("open_url", url)) or {"url": url, "opened": True}))
    monkeypatch.setattr(browser, "play_youtube", lambda query: (events.append(("play_youtube", query)) or {"query": query, "url": f"https://www.youtube.com/watch?v=abc123&autoplay=1", "auto_play": True}))
    monkeypatch.setattr(applications, "open_application", lambda application: (events.append(("open_app", application)) or {"application": application, "status": "launched"}))
    monkeypatch.setattr(app_actions, "play_spotify", lambda query="": (events.append(("play_spotify", query)) or {"application": "Spotify", "query": query}))
    monkeypatch.setattr(desktop, "media_control", lambda action, steps=3, target_app="": (events.append(("media", action, target_app)) or {"action": action, "target_app": target_app, "method": "youtube_k" if target_app == "youtube" else "extended_media_key"}))

    client = TestClient(
        create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    )

    # Turn 1: open youtube -> active_app becomes 'youtube'
    r1 = client.post("/agent/run", json={"message": "open youtube"})
    assert r1.status_code == 200
    cid = r1.json()["conversation_id"]
    assert r1.json()["active_app"] == "youtube"

    # Turn 2: 'play tanmay bhat video' stays in YouTube instead of going to Spotify
    r2 = client.post("/agent/run", json={"conversation_id": cid, "message": "play tanmay bhat video"})
    assert r2.status_code == 200
    assert r2.json()["steps"][0]["tool"] == "play_youtube"
    assert ("play_youtube", "tanmay bhat") in events

    # Turn 3: 'pause it' targets youtube
    r3 = client.post("/agent/run", json={"conversation_id": cid, "message": "pause it"})
    assert r3.status_code == 200
    assert ("media", "play_pause", "youtube") in events

    # Turn 4: explicitly switch to Spotify -> 'play blinding lights' follows into Spotify
    r4 = client.post("/agent/run", json={"conversation_id": cid, "message": "open spotify"})
    assert r4.status_code == 200
    assert r4.json()["active_app"] == "spotify"

    r5 = client.post("/agent/run", json={"conversation_id": cid, "message": "play blinding lights"})
    assert r5.status_code == 200
    assert r5.json()["steps"][0]["tool"] == "play_spotify"
    assert ("play_spotify", "blinding lights") in events


def test_play_spotify_normalizes_plus_and_invokes_play(monkeypatch):
    from backend.tools import app_actions, keyboard

    opened_uris: list[str] = []
    clicked: list[tuple[int, str]] = []

    monkeypatch.setattr(app_actions.os, "startfile", lambda uri: opened_uris.append(uri))
    monkeypatch.setattr(app_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(app_actions, "_find_spotify_hwnd", lambda: 4242)
    monkeypatch.setattr(
        app_actions,
        "_click_spotify_play_button",
        lambda hwnd, q: (clicked.append((hwnd, q)) or True),
    )

    res = app_actions.play_spotify("Binding+Nights")
    assert res["query"] == "Binding Nights"
    assert res["uri"] == "spotify:search:Binding%20Nights"
    assert res["auto_play"] is True
    assert opened_uris == ["spotify:search:Binding%20Nights"]
    assert clicked == [(4242, "Binding Nights")]


def test_available_models_and_youtube_follow_up_play_video(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import browser

    played: list[str] = []
    monkeypatch.setattr(browser, "web_search", lambda query, engine="google": {"engine": engine, "query": query, "url": f"https://www.youtube.com/results?search_query={query}", "opened": True})
    monkeypatch.setattr(browser, "play_youtube", lambda query: (played.append(query) or {"query": query, "url": "https://www.youtube.com/watch?v=xyz12345678&autoplay=1", "auto_play": True}))

    client = TestClient(
        create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    )

    avail = client.get("/config/models/available").json()
    assert "groq" in avail and "gemini" in avail and "local" in avail
    assert "openai/gpt-oss-120b" in avail["groq"]

    switched = client.post(
        "/config/llm",
        json={"provider": "groq", "smart_model": "openai/gpt-oss-120b"},
    )
    assert switched.status_code == 200
    assert switched.json()["models"]["smart_model"] == "openai/gpt-oss-120b"

    # Search YouTube first, then say 'play the video' -> auto-plays that query
    r1 = client.post("/agent/run", json={"message": "search youtube for tanmay bhat"})
    cid = r1.json()["conversation_id"]
    r2 = client.post("/agent/run", json={"conversation_id": cid, "message": "play the video"})
    assert r2.status_code == 200
    assert r2.json()["steps"][0]["tool"] == "play_youtube"
    assert played == ["tanmay bhat"]


def test_spotify_fails_honestly_when_playback_unconfirmed_and_fuzzy_matches(monkeypatch):
    from backend.tools import app_actions, keyboard

    # Phonetic fuzzy score recognizes typos like 'unne kanathe' vs 'Unnai Kaanadhu Naan'
    score_exact = app_actions._fuzzy_text_score("unne kanathe", "Rasathi Unne Kanathe Nenj")
    score_phonetic = app_actions._fuzzy_text_score("unne kanathe", "Unnai Kaanadhu Naan")
    score_unrelated = app_actions._fuzzy_text_score("unne kanathe", "Bohemian Rhapsody")
    assert score_exact > score_unrelated
    assert score_phonetic > score_unrelated

    monkeypatch.setattr(app_actions.os, "startfile", lambda _uri: None)
    monkeypatch.setattr(app_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(app_actions, "_find_spotify_hwnd", lambda: 4242)
    monkeypatch.setattr(app_actions, "_click_spotify_play_button", lambda _h, _q: False)

    with pytest.raises(RuntimeError, match="could not confirm playback started"):
        app_actions.play_spotify("unne kanathe")


def test_whatsapp_blocks_unknown_contact_and_sends_verified_contact(monkeypatch):
    from backend.tools import app_actions, keyboard

    # Contact matching rejects non-existent contacts strictly
    assert app_actions._contact_name_matches("arun ramesh", "Arun Ramesh") is True
    assert app_actions._contact_name_matches("arun ramesh", "Arun") is False
    assert app_actions._contact_name_matches("arun ramesh", "Jishnu") is False

    typed: list[str] = []
    pressed: list[str] = []

    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(app_actions, "_find_whatsapp_hwnd", lambda: 999)
    monkeypatch.setattr(keyboard, "type_text", lambda text, **kw: typed.append(text) or {"typed_chars": len(text)})
    monkeypatch.setattr(keyboard, "press_hotkey", lambda key: pressed.append(key) or {"hotkey": key})

    def _not_found(_hwnd, contact):
        raise ValueError(f"Contact '{contact}' was not found in WhatsApp. No message was sent.")

    monkeypatch.setattr(app_actions, "_verify_and_select_whatsapp_contact", _not_found)

    with pytest.raises(ValueError, match="not found in WhatsApp"):
        app_actions.send_whatsapp_message("arun ramesh", "Hello there", send=True)

    # Search typed contact, aborted on esc, and NEVER typed or sent message body!
    assert typed == ["arun ramesh"]
    assert "esc" in pressed
    assert "Hello there" not in typed

    typed.clear()
    pressed.clear()
    monkeypatch.setattr(app_actions, "_verify_and_select_whatsapp_contact", lambda _h, _c: "Mom")
    res = app_actions.send_whatsapp_message("Mom", "On my way", send=True)
    assert res["sent"] is True
    assert res["contact"] == "Mom"
    assert "On my way" in typed
    assert "enter" in pressed


def test_smart_media_query_typo_refinement(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import app_actions

    played: list[str] = []
    monkeypatch.setattr(
        app_actions,
        "play_spotify",
        lambda query="": (played.append(query) or {"application": "Spotify", "query": query, "auto_play": True}),
    )

    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    app.state.controller.router.smart_url = "https://api.groq.com/openai/v1"
    app.state.controller.router.smart_api_key = "test-groq-key"
    app.state.controller.router.smart_model = "qwen/qwen3.8-27b"
    app.state.controller.router._rebuild_smart_client()
    app.state.controller.router.complete_with_meta = (
        lambda **kw: ('{"query": "Unnai Kaanadhu Naan"}', "groq · qwen/qwen3.8-27b")
    )

    client = TestClient(app)
    resp = client.post("/agent/run", json={"message": "play unne kanathe on spotify"})
    assert resp.status_code == 200
    assert played == ["Unnai Kaanadhu Naan"]
    assert "Playing 'Unnai Kaanadhu Naan' on Spotify." in resp.json()["reply"]


def test_my_computer_resolution_and_chrome_profile_session(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import applications, browser

    # "open my computer" maps to This PC Explorer instead of compmgmt.msc
    pc_spec = applications.resolve_app("my computer")
    assert pc_spec.canonical_name == "This PC"
    assert pc_spec.launch_args == ("shell:MyComputerFolder",)

    fake_profiles = [
        {"directory": "Default", "name": "Person 1", "gaia_name": "Abhijith Babu", "user_name": ""},
        {"directory": "Profile 12", "name": "Mclovin", "gaia_name": "Mclovin", "user_name": ""},
        {"directory": "Profile 20", "name": "Work", "gaia_name": "Abhijith Babu", "user_name": ""},
    ]
    monkeypatch.setattr(applications, "list_chrome_profiles", lambda: fake_profiles)

    events: list[tuple] = []
    monkeypatch.setattr(
        applications,
        "open_application",
        lambda application, profile=None: (
            events.append(("open_app", application, profile))
            or {"application": "Google Chrome", "status": "launched"}
        ),
    )
    monkeypatch.setattr(
        applications,
        "open_chrome_profile",
        lambda profile, url=None: (
            events.append(("open_profile", profile, url))
            or {
                "application": "Google Chrome",
                "profile_directory": "Profile 12",
                "profile_name": "Mclovin",
                "url": url,
                "status": "launched",
            }
        ),
    )
    monkeypatch.setattr(
        browser,
        "open_url",
        lambda url, profile=None: (
            events.append(("open_url", url, profile))
            or {"url": url, "profile": profile, "opened": True}
        ),
    )

    client = TestClient(
        create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    )

    r1 = client.post("/agent/run", json={"message": "open chrome"})
    assert r1.status_code == 200
    cid = r1.json()["conversation_id"]
    assert r1.json()["active_app"] == "chrome"

    # Follow-up naming a Chrome profile opens that profile and sticks it to the session
    r2 = client.post("/agent/run", json={"conversation_id": cid, "message": "open Mclovin"})
    assert r2.status_code == 200
    assert r2.json()["steps"][0]["tool"] == "open_chrome_profile"
    assert ("open_profile", "Mclovin", None) in events

    # Subsequent URL automatically opens in the active Chrome profile
    r3 = client.post("/agent/run", json={"conversation_id": cid, "message": "open github.com"})
    assert r3.status_code == 200
    assert ("open_url", "github.com", "Profile 12") in events


def test_spotify_ui_search_fallback_recovers_from_uri_loading(monkeypatch):
    from backend.tools import app_actions, keyboard

    calls: list[str] = []
    monkeypatch.setattr(app_actions.os, "startfile", lambda uri: calls.append(f"uri:{uri}"))
    monkeypatch.setattr(app_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(app_actions, "_find_spotify_hwnd", lambda: 777)

    attempt_state = {"count": 0}

    def _fake_play(hwnd, query):
        attempt_state["count"] += 1
        # Simulate spotify:search URI spinning until _search_in_spotify_ui runs
        return attempt_state["count"] >= 3

    monkeypatch.setattr(app_actions, "_click_spotify_play_button", _fake_play)
    monkeypatch.setattr(
        app_actions,
        "_search_in_spotify_ui",
        lambda hwnd, query: (calls.append(f"ui_search:{query}") or True),
    )

    res = app_actions.play_spotify("vathi raid")
    assert res["auto_play"] is True
    assert "ui_search:vathi raid" in calls


def _make_pcm_wav(amplitude: int, duration_sec: float = 0.5, sample_rate: int = 16000) -> bytes:
    import io
    import struct
    import wave

    count = int(sample_rate * duration_sec)
    samples = [amplitude if i % 2 == 0 else -amplitude for i in range(count)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{count}h", *samples))
    return buf.getvalue()


def test_voice_transcriber_groq_failover_fallback_and_silence_guard(monkeypatch):
    from types import SimpleNamespace
    from backend.voice import VoiceTranscriber

    silent_wav = _make_pcm_wav(amplitude=10, duration_sec=0.5)
    speech_wav = _make_pcm_wav(amplitude=1800, duration_sec=0.5)

    calls: list[tuple[str, dict]] = []

    class FakeAudioTranscriptions:
        def __init__(self, key: str) -> None:
            self.key = key

        def create(self, **kwargs):
            calls.append((self.key, kwargs))
            if self.key == "bad-key":
                raise RuntimeError("rate limited")
            return SimpleNamespace(text="open chrome Mclovin profile")

    vt = VoiceTranscriber(groq_api_keys=["bad-key", "good-key"])
    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=FakeAudioTranscriptions(key))
        ),
    )

    # Near-silent clip skips API/model entirely
    assert vt.transcribe_wav_bytes(silent_wav) == ""
    assert calls == []

    # Speech fails over from bad-key to good-key with domain hints + turbo model
    text = vt.transcribe_wav_bytes(speech_wav)
    assert text == "open chrome Mclovin profile"
    assert [c[0] for c in calls] == ["bad-key", "good-key"]
    assert calls[1][1]["model"] == "whisper-large-v3-turbo"
    assert calls[1][1]["language"] == "en"
    assert "Peter Pool" in calls[1][1]["prompt"]

    # Fast partial mode skips cold local model load if cloud fails; final mode falls back to local
    vt_down = VoiceTranscriber(groq_api_keys=["bad-key"])
    monkeypatch.setattr(
        vt_down,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=FakeAudioTranscriptions(key))
        ),
    )
    local_calls: list[str] = []
    monkeypatch.setattr(vt_down, "_transcribe_local", lambda wav, prompt: (local_calls.append(prompt) or "local fallback"))
    assert vt_down.transcribe_wav_bytes(speech_wav, fast=True) == ""
    assert local_calls == []
    assert vt_down.transcribe_wav_bytes(speech_wav, fast=False) == "local fallback"
    assert len(local_calls) == 1


def test_voice_transcribe_fast_query_param(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)

    seen: list[bool] = []
    app.state.transcriber.transcribe_wav_bytes = lambda data, fast=False: (
        seen.append(fast) or ("live partial" if fast else "final text")
    )
    client = TestClient(app)

    r_fast = client.post(
        "/voice/transcribe?fast=true",
        files={"audio": ("partial.wav", b"RIFF1234WAVE", "audio/wav")},
    )
    assert r_fast.status_code == 200
    assert r_fast.json()["text"] == "live partial"
    assert seen == [True]


def test_voice_activity_detector_auto_stop_and_timeout():
    from backend.voice import VoiceActivityDetector

    # Initial silence -> timeout after 4.5s without speech
    vad_quiet = VoiceActivityDetector(start_ts=0.0)
    assert vad_quiet.process_rms(rms=60.0, chunk_seconds=0.1, now=0.1) == "idle"
    assert vad_quiet.process_rms(rms=60.0, chunk_seconds=0.1, now=4.6) == "timeout"

    # Brief tap (<0.12s) does not prematurely trigger stop_silence
    vad_tap = VoiceActivityDetector(start_ts=0.0)
    assert vad_tap.process_rms(rms=900.0, chunk_seconds=0.05, now=0.5) == "speech"
    assert vad_tap.process_rms(rms=50.0, chunk_seconds=0.1, now=2.0) == "silence"

    # Real utterance -> trailing silence triggers stop_silence after 0.95s
    vad = VoiceActivityDetector(start_ts=0.0)
    assert vad.process_rms(rms=80.0, chunk_seconds=0.1, now=0.1) == "idle"
    assert vad.process_rms(rms=1200.0, chunk_seconds=0.15, now=0.5) == "speech"
    assert vad.process_rms(rms=1100.0, chunk_seconds=0.15, now=0.8) == "speech"
    assert vad.process_rms(rms=70.0, chunk_seconds=0.1, now=1.4) == "silence"
    assert vad.process_rms(rms=70.0, chunk_seconds=0.1, now=1.8) == "stop_silence"


def test_whatsapp_uia_retry_recovers_and_clicks_contact(monkeypatch):
    from backend.tools import app_actions, keyboard

    # Timestamp/preview stripping avoids false positives from message bodies mentioning another name
    assert app_actions._extract_whatsapp_title("Arun 3:18 pm ask abid later") == "Arun"
    assert app_actions._extract_whatsapp_title("Abid") == "Abid"
    assert app_actions._contact_name_matches("abid", app_actions._extract_whatsapp_title("Arun 3:18 pm ask abid later")) is False

    attempts = {"n": 0}
    clicks: list[tuple[int, int]] = []

    def _flaky_probe(_hwnd, _contact):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise OSError((-2147220991, "An event was unable to invoke any of the subscribers", None))
        return (False, False, ("Abid", (60, 180, 520, 240)), 3)

    monkeypatch.setattr(app_actions, "_probe_whatsapp_sidebar", _flaky_probe)
    monkeypatch.setattr(app_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(app_actions, "_win32_click", lambda x, y: clicks.append((x, y)))

    matched = app_actions._verify_and_select_whatsapp_contact(12345, "abid")
    assert matched == "Abid"
    assert attempts["n"] == 2
    assert len(clicks) == 1
    assert 60 < clicks[0][0] < 300 and 180 < clicks[0][1] < 240


def test_whatsapp_person_selection_ignores_groups_and_messages_section():
    from backend.tools import app_actions

    rows = [
        ("DoomsDay 5:14 pm Abhinav : Sticker", (58, 180, 520, 248)),
        ("Abhinav, Arun, Jishnu Yesterday hi", (58, 250, 520, 318)),
        ("Abhinav Work Group 4:10 pm ~Abhinav : check", (58, 320, 520, 388)),
        ("Abhinav Kili New 12:43 pm Thanks mahn", (58, 420, 520, 488)),
        ("O T F K 3:00 pm Abhinav mentioned you", (58, 560, 520, 628)),
    ]
    # Picks the 1:1 person under Contacts (y=420) and skips groups + Messages hits (y >= 540)
    picked = app_actions._select_best_whatsapp_candidate(
        "abhinav",
        rows,
        contacts_top=400,
        messages_top=540,
    )
    assert picked is not None
    assert picked[0] == "Abhinav Kili New"

    # If ONLY groups / Messages hits mention the person, reject rather than texting a group
    group_only = [
        ("DoomsDay 5:14 pm Abhinav : Sticker", (58, 180, 520, 248)),
        ("Abhinav, Arun Yesterday", (58, 250, 520, 318)),
        ("Abhinav Yesterday hi", (58, 560, 520, 628)),  # below Messages header
    ]
    assert (
        app_actions._select_best_whatsapp_candidate("abhinav", group_only, messages_top=540)
        is None
    )


def test_brave_app_launch_explicit_url_and_session_stickiness(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import applications, browser

    assert applications.resolve_app("brave").canonical_name == "Brave"

    events: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        applications,
        "open_application",
        lambda application, profile=None: (
            events.append(("open_app", application))
            or {"application": "Brave" if "brave" in application.lower() else application, "status": "launched"}
        ),
    )
    monkeypatch.setattr(
        applications,
        "open_browser_url",
        lambda browser_name, url: (
            events.append(("browser_url", browser_name, url))
            or {"browser": browser_name, "url": url, "opened": True}
        ),
    )

    client = TestClient(
        create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    )

    r1 = client.post("/agent/run", json={"message": "open youtube.com in brave"})
    assert r1.status_code == 200
    assert ("browser_url", "brave", "https://youtube.com") in events

    r2 = client.post("/agent/run", json={"message": "open brave"})
    assert r2.status_code == 200
    cid = r2.json()["conversation_id"]
    assert ("open_app", "brave") in events

    r3 = client.post("/agent/run", json={"conversation_id": cid, "message": "open github.com"})
    assert r3.status_code == 200
    assert ("browser_url", "brave", "https://github.com") in events


def test_read_screen_and_whatsapp_select_delete_confirmation_flow(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import app_actions, screen

    # 1. Screen reader returns structured UIA + vision summary on "what is on my screen?"
    monkeypatch.setattr(
        screen,
        "read_ui_elements",
        lambda window_title="", max_items=55: {
            "window_title": "WhatsApp",
            "window_rect": [0, 0, 1536, 816],
            "elements": [{"kind": "button", "text": "Send", "center": [1200, 760]}],
            "count": 1,
        },
    )
    monkeypatch.setattr(screen, "_capture_screen_jpeg_b64", lambda: ("ZmFrZQ==", 1536, 816))
    monkeypatch.setattr(
        screen,
        "_analyze_screen_with_vision",
        lambda **kw: ("WhatsApp is open showing your chat with Abid.", "gemini-2.5-flash"),
    )

    # Unconfirmed direct call to delete_whatsapp_message must raise ValueError before monkeypatch
    with pytest.raises(ValueError, match="Confirmation required"):
        app_actions.delete_whatsapp_message(message_text="hi", confirmed=False)

    actions_seen: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        app_actions,
        "select_whatsapp_message",
        lambda message_text="", contact="": (
            actions_seen.append(("select", message_text, contact))
            or {"application": "WhatsApp", "selected": True, "mode": "Select", "message": "hi"}
        ),
    )
    monkeypatch.setattr(
        app_actions,
        "delete_whatsapp_message",
        lambda message_text="", contact="", for_everyone=True, confirmed=False: (
            actions_seen.append(("delete", message_text, for_everyone, confirmed))
            or {
                "application": "WhatsApp",
                "deleted": True,
                "scope": "Delete for everyone" if for_everyone else "Delete for me",
                "message": "hi",
            }
        ),
    )

    client = TestClient(
        create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    )

    r_screen = client.post("/agent/run", json={"message": "what is on my screen?"})
    assert r_screen.status_code == 200
    assert r_screen.json()["steps"][0]["tool"] == "read_screen"
    assert "WhatsApp is open" in r_screen.json()["reply"]

    # 3. Select + Delete flow with confirmation gate

    r_sel = client.post("/agent/run", json={"message": "select message saying hi in whatsapp"})
    assert r_sel.status_code == 200
    cid = r_sel.json()["conversation_id"]
    assert ("select", "hi", "") in actions_seen

    r_del_ask = client.post(
        "/agent/run",
        json={"conversation_id": cid, "message": "delete my last message saying hi"},
    )
    assert r_del_ask.status_code == 200
    assert r_del_ask.json()["intent"] == "clarify"
    assert len([a for a in actions_seen if a[0] == "delete"]) == 0

    r_del_yes = client.post(
        "/agent/run",
        json={"conversation_id": cid, "message": "yes"},
    )
    assert r_del_yes.status_code == 200
    assert r_del_yes.json()["steps"][0]["tool"] == "delete_whatsapp_message"
    assert ("delete", "hi", True, True) in actions_seen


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


def test_open_folder_and_play_local_media_from_videos(isolated_env, monkeypatch):
    tmp_path, workspace, db_path = isolated_env
    fake_home = tmp_path / "fake_home"
    videos_dir = fake_home / "Videos"
    movie_dir = videos_dir / "Project Hail Mary"
    movie_dir.mkdir(parents=True)
    real_movie = movie_dir / "Project.Hail.Mary.2026.1080p.mkv"
    real_movie.write_bytes(b"0" * 4096)
    sample_clip = movie_dir / "hail.mary.sample.mp4"
    sample_clip.write_bytes(b"0" * 128)
    other_movie = videos_dir / "Superbad.2007.mp4"
    other_movie.write_bytes(b"0" * 2048)

    monkeypatch.setattr(files.Path, "home", classmethod(lambda cls: fake_home))

    launched: list[list[str]] = []

    class _FakeProc:
        pid = 111

    monkeypatch.setattr(files.subprocess, "Popen", lambda cmd, **kw: (launched.append(list(cmd)) or _FakeProc()))

    from backend.tools import applications, browser

    monkeypatch.setattr(applications, "_find_executable", lambda _c: r"C:\VLC\vlc.exe")
    yt_calls: list[str] = []
    monkeypatch.setattr(browser, "play_youtube", lambda q, **kw: (yt_calls.append(q) or {"query": q}))

    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    client = TestClient(
        create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    )

    # 1. Write sandbox still blocks writes outside workspace
    with pytest.raises(PermissionError, match="Access denied"):
        files.create_file(str(videos_dir / "nope.txt"), "bad", allowed_dirs=[workspace])

    # 2. 'go to videos folder' opens real Videos path in Explorer directly
    r1 = client.post("/agent/run", json={"message": "go to videos folder"})
    assert r1.status_code == 200
    cid = r1.json()["conversation_id"]
    assert r1.json()["steps"][0]["tool"] == "open_folder"
    assert ["explorer.exe", str(videos_dir.resolve())] in launched

    # 3. 'play hail mary movie from the videos folder' plays local MKV in VLC, NOT YouTube!
    r2 = client.post(
        "/agent/run",
        json={"conversation_id": cid, "message": "play hail mary movie from the videos folder"},
    )
    assert r2.status_code == 200
    assert r2.json()["steps"][0]["tool"] == "play_local_media"
    assert yt_calls == []
    assert [r"C:\VLC\vlc.exe", str(real_movie.resolve())] in launched

    # 4. Sticky active folder lets follow-up 'play superbad' play locally from Videos
    r3 = client.post("/agent/run", json={"conversation_id": cid, "message": "play superbad"})
    assert r3.status_code == 200
    assert r3.json()["steps"][0]["tool"] == "play_local_media"
    assert [r"C:\VLC\vlc.exe", str(other_movie.resolve())] in launched


def test_screen_plain_text_top_bar_uia_and_vision_click_grounding(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import app_actions, desktop, screen

    cleaned = screen._sanitize_plain_text("**Main Window:**\n* **Top Bar:** `Auctions` button")
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "Main Window:" in cleaned
    assert "• Top Bar: Auctions button" in cleaned

    monkeypatch.setattr(screen, "_get_peter_pool_overlay_rects", lambda: [])
    monkeypatch.setattr(screen, "_get_visible_window_titles", lambda limit=10: ["Brave - Auctions"])
    monkeypatch.setattr(
        screen,
        "read_ui_elements",
        lambda window_title="", max_items=90: {
            "window_title": "Brave - Auctions",
            "window_rect": [0, 0, 1536, 864],
            "elements": [
                {"kind": "link", "region": "top-bar", "text": "Open Auctions", "center": [420, 95]},
                {"kind": "text", "region": "main", "text": "Open Auctions history", "center": [600, 400]},
            ],
            "count": 2,
        },
    )
    monkeypatch.setattr(screen, "_capture_screen_jpeg_b64", lambda: ("ZmFrZQ==", 1000, 500))
    monkeypatch.setattr(
        screen,
        "_analyze_screen_with_vision",
        lambda **kw: (screen._sanitize_plain_text("**Brave** top bar has **Open Auctions**."), "gemini-2.5-flash"),
    )

    clicks: list[tuple[int, int]] = []
    monkeypatch.setattr(desktop, "switch_window", lambda title: {"title": title, "focused": True})
    monkeypatch.setattr(app_actions, "_win32_click", lambda x, y: clicks.append((x, y)))

    client = TestClient(
        create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    )

    # 1. 'what is in my screen' matches fast-path and strips Markdown **
    r1 = client.post("/agent/run", json={"message": "what is in my screen"})
    assert r1.status_code == 200
    cid = r1.json()["conversation_id"]
    assert r1.json()["steps"][0]["tool"] == "read_screen"
    assert "**" not in r1.json()["reply"]

    # 2. 'click open auctions in top bar' hits the top-bar link directly via UIA
    r2 = client.post("/agent/run", json={"conversation_id": cid, "message": "click open auctions in top bar"})
    assert r2.status_code == 200
    assert r2.json()["steps"][0]["tool"] == "click_screen_element"
    assert clicks[-1] == (420, 95)

    # 3. Vision coordinate grounding fallback clicks visual buttons missing from UIA
    monkeypatch.setattr(screen, "_locate_element_via_vision", lambda **kw: (780, 120, "Profile Avatar"))
    r3 = client.post("/agent/run", json={"conversation_id": cid, "message": "press the profile avatar icon"})
    assert r3.status_code == 200
    assert r3.json()["steps"][0]["output"]["method"] == "vision"
    assert clicks[-1] == (780, 120)


def test_reminder_when_first_parsing_and_notifications_feed(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    client = TestClient(app)

    # Deterministic when-first phrasing ("remind me at 10:10 am about going outside")
    r_when_first = client.post(
        "/agent/run",
        json={"message": "remind me at 10:10 am about going outside"},
    )
    assert r_when_first.status_code == 200
    assert r_when_first.json()["model_used"] == "local · fast-path"
    assert r_when_first.json()["steps"][0]["tool"] == "create_reminder"
    assert r_when_first.json()["steps"][0]["output"]["title"] == "going outside"

    # Triggered notifications are exposed via GET /reminders/notifications?since=<seq>
    past_iso = (datetime.now().astimezone() - timedelta(minutes=2)).isoformat(timespec="seconds")
    reminders.create_reminder(app.state.db, "Go outside now", past_iso)
    app.state.scheduler.notifier = lambda title, body: {"delivered": False, "toast_enabled": False, "error": "disabled"}

    due = app.state.scheduler.check_once()
    assert [d["title"] for d in due] == ["Go outside now"]

    feed = client.get("/reminders/notifications", params={"since": 0}).json()
    assert feed["latest_seq"] == 1
    assert len(feed["notifications"]) == 1
    assert feed["notifications"][0]["title"] == "Go outside now"
    assert feed["notifications"][0]["seq"] == 1

    # Polling again with since=1 returns empty list
    feed2 = client.get("/reminders/notifications", params={"since": 1}).json()
    assert feed2["latest_seq"] == 1
    assert feed2["notifications"] == []


def test_alert_hub_whatsapp_gmail_rules_and_fast_paths(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.alerts.gmail_watcher import GmailWatcher, _decode_mime_header
    from backend.alerts.whatsapp_watcher import WhatsAppWatcher, parse_whatsapp_sidebar_row
    from backend.alerts.win_toast_watcher import classify_toast_source

    # 1. Toast source classification & WhatsApp sidebar row parsing
    assert classify_toast_source("WhatsApp", "5319275A.WhatsAppDesktop!App", ["Mom", "Call me"]) == "whatsapp"
    assert classify_toast_source("Google Chrome", "Chrome", ["Inbox - user@gmail.com - Gmail", "New message"]) == "gmail"
    assert classify_toast_source("Windows PowerShell", "powershell", ["Desktop Agent Reminder", "Go outside"]) is None

    parsed = parse_whatsapp_sidebar_row("Mom, 2 unread messages, 10:15 AM Call me back")
    assert parsed is not None
    assert parsed["unread"] is True
    assert parsed["sender"].startswith("Mom")
    assert _decode_mime_header("=?utf-8?q?Security_alert?=") == "Security alert"

    # 2. WhatsAppWatcher detects both explicit unread rows AND WebView2 preview changes (even when tray-hidden), ignoring 'You:' outgoing msgs
    rows_seq = [
        ["Arun 09:00 am Old msg", "Home 10:53 am This message was deleted", "Friend2 11:05 am Hi"],
        [
            "Arun 09:00 am Old msg",
            "Home 10:58 am Dinner is ready",
            "Mom, 1 unread message, 10:58 am Where are you?",
            "Friend 10:58 am You: On my way",
            "Friend2 11:06 am Hi",
        ],
        [
            "Arun 09:00 am Old msg",
            "Home 10:58 am Dinner is ready",
            "Mom, 1 unread message, 10:58 am Where are you?",
            "Friend2 Yesterday Hi",
        ],
    ]
    wa = WhatsAppWatcher()
    wa.app_running = True
    monkeypatch.setattr(wa, "_scan_sidebar_rows", lambda: rows_seq.pop(0))
    assert wa.poll() == []  # baseline
    wa_events = wa.poll()
    assert len(wa_events) == 3
    assert {e["sender"] for e in wa_events} == {"Home", "Mom", "Friend2"}
    assert all(e["source"] == "whatsapp" for e in wa_events)
    assert wa.poll() == []  # midnight rollover (11:06 am -> Yesterday) produces zero false alerts

    # 3. API: rule engine (mute + vip + keyword), deduplication, watchers config privacy, and notifications feed
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    app.state.alert_hub.notifier = lambda title, msg: {"delivered": True, "toast_enabled": True, "error": ""}
    client = TestClient(app)

    assert client.post("/alerts/rules", json={"source": "whatsapp", "rule_type": "mute", "pattern": "college group"}).status_code == 200
    assert client.post("/alerts/rules", json={"source": "gmail", "rule_type": "vip", "pattern": "github"}).status_code == 200

    muted = app.state.alert_hub.ingest_alert("whatsapp", "wa-muted-1", "College Group", "Good morning")
    assert muted is not None and muted["muted"] is True

    vip = app.state.alert_hub.ingest_alert("gmail", "gm-vip-1", "GitHub", "Security alert")
    assert vip is not None and vip["priority"] == "high"
    # Deduplicated external_id returns None
    assert app.state.alert_hub.ingest_alert("gmail", "gm-vip-1", "GitHub", "Security alert") is None

    feed = client.get("/alerts/notifications", params={"since": 0}).json()
    assert feed["latest_seq"] == 1
    assert len(feed["notifications"]) == 1
    assert feed["notifications"][0]["sender"] == "GitHub"

    # Config endpoint stores Gmail app password safely without returning secret
    cfg_res = client.post(
        "/alerts/watchers/config",
        json={"whatsapp_enabled": True, "gmail_enabled": True, "gmail_email": "me@gmail.com", "gmail_app_password": "abcd efgh ijkl mnop"},
    )
    assert cfg_res.status_code == 200
    gmail_status = cfg_res.json()["gmail"]
    assert gmail_status["gmail_email"] == "me@gmail.com"
    assert gmail_status["gmail_password_set"] is True
    assert "abcd" not in json.dumps(cfg_res.json())

    # GmailWatcher IMAP UID baseline & new arrival capture (catches both read & unread new mails)
    class _FakeImap:
        def __init__(self):
            self.calls = 0

        def noop(self):
            return ("OK", [b"Nothing"])

        def select(self, _mailbox, readonly=True):
            return ("OK", [b"2"])

        def uid(self, cmd, _arg, expr):
            if cmd == "search":
                self.calls += 1
                if expr == "ALL":
                    return ("OK", [b"10 11"])
                return ("OK", [b"12"])
            if cmd == "fetch" and "RFC822.SIZE" in expr:
                return ("OK", [(b"12 (RFC822.SIZE 512)", b"")])
            if cmd == "fetch" and "BODY.PEEK" in expr:
                raw = (
                    b"From: Google <no-reply@accounts.google.com>\r\n"
                    b"Subject: Your OTP is 492011\r\n"
                    b"Message-ID: <otp-12@gmail.com>\r\n"
                    b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
                    b"Use 492011 to verify."
                )
                return ("OK", [(b"12 (BODY[] {120}", raw)])
            return ("NO", [])

        def logout(self):
            return ("BYE", [])

    gw = GmailWatcher(settings=settings)
    gw._ensure_imap = lambda _e, _p: _FakeImap()
    assert gw.poll("me@gmail.com", "secret") == []  # baseline captures UID 11
    gm_events = gw.poll("me@gmail.com", "secret")  # next poll captures UID 12
    assert len(gm_events) == 1
    assert gm_events[0]["source"] == "gmail"
    assert "492011" in gm_events[0]["title"]

    # 4. Deterministic controller fast-paths for alerts & rules
    r_list = client.post("/agent/run", json={"message": "check my alerts"})
    assert r_list.status_code == 200
    assert r_list.json()["model_used"] == "local · fast-path"
    assert "GitHub" in r_list.json()["reply"]

    # Dismissing an alert removes it from active GET /alerts feed
    vip_id = vip["id"]
    assert any(a["id"] == vip_id for a in client.get("/alerts").json()["alerts"])
    assert client.post(f"/alerts/{vip_id}/dismiss").status_code == 200
    assert not any(a["id"] == vip_id for a in client.get("/alerts").json()["alerts"])

    r_mute = client.post("/agent/run", json={"message": "mute gmail alerts from newsletter"})
    assert r_mute.status_code == 200
    assert r_mute.json()["steps"][0]["tool"] == "add_alert_rule"

    r_read = client.post("/agent/run", json={"message": "mark all alerts read"})
    assert r_read.status_code == 200
    assert client.get("/alerts").json()["unread_count"] == 0


def test_dynamic_island_punch_hole_compact_and_expand():
    from dynamic_island_win32 import NativeDynamicIsland

    island = NativeDynamicIsland(
        on_new_chat=lambda: None,
        on_voice=lambda: None,
        on_overlay=lambda: None,
        on_close=lambda: None,
        on_wake_toggle=lambda: None,
        wake_enabled=False,
    )
    _, pw_full, ph_full, pill_w_full, pill_h_full, _ = island._render_bitmap()
    assert pill_w_full > pill_h_full
    assert {"logo", "wake", "voice", "overlay", "close"}.issubset(island._hit_boxes.keys())
    island.set_state(wake_enabled=True)
    assert island.wake_enabled is True

    island.set_compact(True, animate=False)
    _, pw_punch, ph_punch, pill_w_punch, pill_h_punch, _ = island._render_bitmap()
    assert pill_w_punch == pill_h_punch
    assert pw_punch == ph_punch
    assert list(island._hit_boxes.keys()) == ["logo"]

    # Processing spinner + bottom output bubble render in Punch-Hole and Island modes
    island.set_state(running=True, status_text="PLANNER: Working...")
    _, pw_proc, ph_proc, _, _, _ = island._render_bitmap()
    assert ph_proc > pill_h_punch
    assert pw_proc > pw_punch
    island.set_state(running=False, status_text="Opened Spotify.")

    island.set_compact(False, animate=False)
    _, _, ph_full_out, pill_w_restored, pill_h_restored, _ = island._render_bitmap()
    assert pill_w_restored == pill_w_full
    assert ph_full_out > pill_h_restored

    # Long output populates scroll bounds and resets on new output
    long_text = "\n".join(f"Line {i}: details about task output" for i in range(1, 12))
    island.set_state(running=False, status_text=long_text)
    island._render_bitmap()
    assert island._max_scroll > 0
    island._scroll_line = 2
    island._render_bitmap()
    assert island._scroll_line == 2
    island.set_state(status_text="Short reset")
    assert island._scroll_line == 0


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


def test_clean_text_for_speech_and_neural_speaker_stop():
    from backend.tts import NeuralSpeaker, clean_text_for_speech

    cleaned = clean_text_for_speech("**Hello** check https://example.com/watch?v=1 `code` now")
    assert cleaned == "Hello check that link code now"

    events = []
    speaker = NeuralSpeaker(on_state_change=lambda speaking, mid: events.append((speaking, mid)))
    speaker.is_speaking = True
    speaker.current_msg_id = "m-1"
    speaker.stop()
    assert speaker.is_speaking is False
    assert speaker._stop_event.is_set()
    assert events[-1] == (False, None)


def test_voice_speak_endpoint_returns_mp3(isolated_env, monkeypatch):
    import backend.tts as tts_mod

    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    client = TestClient(app)

    monkeypatch.setattr(tts_mod, "synthesize_edge_mp3", lambda text, voice=tts_mod.DEFAULT_EDGE_VOICE: b"ID3-TEST-MP3")

    res = client.post("/voice/speak", json={"text": "Hello Abhijith, battery is at 90 percent."})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("audio/mpeg")
    assert res.content == b"ID3-TEST-MP3"

    bad = client.post("/voice/speak", json={"text": "   **   "})
    assert bad.status_code == 422


def test_wake_phrase_matching_variants():
    from backend.wake_word import matches_wake_phrase

    assert matches_wake_phrase("Hey Peter, open Spotify") == "hey peter"
    assert matches_wake_phrase("Hi Peter, open Spotify") == "hi peter"
    assert matches_wake_phrase("hi, peter!") == "hi, peter"
    assert matches_wake_phrase("High Peter check battery") == "high peter"
    assert matches_wake_phrase("Hi Pete what time is it") == "hey peter"
    assert matches_wake_phrase("hey peter!") == "hey peter"
    assert matches_wake_phrase("A Peter, what time is it") == "hey peter"
    assert matches_wake_phrase("Peter Pool check my mail") == "peter pool"
    assert matches_wake_phrase("Hey Jarvis play music") == "hey jarvis"
    assert matches_wake_phrase("Open notepad and write notes") is None
    assert matches_wake_phrase("Say hello to Peter tomorrow") is None


def test_wake_word_listener_barge_in_and_echo_grace():
    import numpy as np
    from backend.wake_word import WakeWordListener

    wakes = []
    barges = []
    speaking = {"active": True, "started_at": 100.0}

    listener = WakeWordListener(
        on_wake=wakes.append,
        on_barge_in=barges.append,
        is_tts_speaking=lambda: speaking["active"],
        tts_started_at=lambda: speaking["started_at"],
    )
    listener.enabled = True

    loud_chunk = np.full((1280,), 2200, dtype=np.int16)

    # Inside 380ms echo grace period -> ignored so TTS speaker doesn't interrupt itself
    listener._process_chunk(loud_chunk, 100.15)
    listener._process_chunk(loud_chunk, 100.25)
    assert barges == []

    # After grace period -> 3 loud speech chunks trigger barge-in with seed frames
    listener._process_chunk(loud_chunk, 100.50)
    listener._process_chunk(loud_chunk, 100.58)
    listener._process_chunk(loud_chunk, 100.66)
    assert len(barges) == 1
    assert len(barges[0]) == 3

    # Paused state ignores audio completely
    listener.pause_for_capture()
    listener._process_chunk(loud_chunk, 100.90)
    listener._process_chunk(loud_chunk, 100.98)
    assert len(barges) == 1


def test_wake_word_calibrates_high_noise_floor_and_ignores_hum():
    import numpy as np
    from backend.wake_word import WakeWordListener

    spot_calls = []
    listener = WakeWordListener(on_wake=lambda p: None)
    listener.enabled = True
    listener._check_hey_peter_async = lambda snap: spot_calls.append(len(snap))

    # Simulate a noisy laptop mic with ~700 RMS steady room hum
    hum_chunk = np.full((1280,), 700, dtype=np.int16)
    for i in range(25):
        listener._process_chunk(hum_chunk, 10.0 + i * 0.08)

    assert listener._ambient_rms >= 600.0
    assert listener._speech_frames == 0
    assert spot_calls == []


def test_voice_vad_calibrates_noisy_mic_and_rejects_whisper_hallucinations(monkeypatch):
    import io
    import wave
    import numpy as np
    from types import SimpleNamespace
    from backend.voice import VoiceActivityDetector, VoiceTranscriber

    # 1. Noisy mic calibration at ~700 RMS should never trigger phantom speech
    vad = VoiceActivityDetector(start_ts=0.0, base_threshold=460.0)
    assert vad.process_rms(rms=700.0, chunk_seconds=0.1, now=0.05) == "idle"
    assert vad.process_rms(rms=720.0, chunk_seconds=0.1, now=0.15) == "idle"
    assert vad.process_rms(rms=710.0, chunk_seconds=0.1, now=0.35) == "idle"
    assert vad.speech_started is False

    # 2. Whisper verbose_json low-confidence / high no_speech_prob hallucination is dropped
    t = np.linspace(0, 0.5, 8000, endpoint=False)
    samples = (1200 * np.sin(2 * np.pi * 220 * t)).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(samples.tobytes())
    wav_bytes = buf.getvalue()

    class HallucinatingTranscriptions:
        def create(self, **_kwargs):
            return SimpleNamespace(
                text="Hey Peter, open Chrome",
                segments=[{"no_speech_prob": 0.86, "avg_logprob": -1.35}],
            )

    vt = VoiceTranscriber(groq_api_keys=["fake-key"])
    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=HallucinatingTranscriptions())
        ),
    )
    assert vt.transcribe_wav_bytes(wav_bytes) == ""

    # 3. Direct silence artifact phrase ("Hey Peter.") is suppressed even without segments
    class ArtifactTranscriptions:
        def create(self, **_kwargs):
            return SimpleNamespace(text="Hey Peter.")

    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=ArtifactTranscriptions())
        ),
    )
    assert vt.transcribe_wav_bytes(wav_bytes) == ""


def test_gmail_primary_only_filtering_and_toggle(isolated_env, monkeypatch):
    import email
    from backend.alerts.gmail_watcher import GmailWatcher, is_gmail_message_primary

    # 1. Label & header checks distinguish Primary vs Promotions/Social
    assert is_gmail_message_primary(r'(\Inbox \Important "Category Personal")') is True
    assert is_gmail_message_primary(r'(\Inbox "Category Promotions")') is False
    assert is_gmail_message_primary(r'(\Inbox "Category Social")') is False
    promo_msg = email.message_from_string(
        "From: Store <deals@shop.com>\r\nSubject: 50% OFF\r\nList-Unsubscribe: <mailto:u@shop.com>\r\nPrecedence: bulk\r\n\r\nSale"
    )
    assert is_gmail_message_primary("", promo_msg) is False

    # 2. Fake IMAP mailbox verifying UID advance + primary_only=True excludes promo/social
    class FakeImap:
        def select(self, *_args, **_kwargs):
            return ("OK", [b"10"])

        def uid(self, cmd, _charset, *args):
            if cmd == "search":
                if args and args[0] == "ALL":
                    return ("OK", [b"100"])
                if "X-GM-RAW" in args:
                    return ("OK", [b"101"])
                return ("OK", [b"101 102"])
            if cmd == "fetch":
                uid_str = str(_charset)
                spec = str(args[0]) if args else ""
                if "X-GM-LABELS" in spec:
                    lbl = b'(\\Inbox)' if uid_str == "101" else b'(\\Inbox "Category Promotions")'
                    return ("OK", [(b"101 (X-GM-LABELS " + lbl + b")",)])
                if "RFC822.SIZE" in spec:
                    return ("OK", [b"1 (RFC822.SIZE 512)"])
                raw = (
                    b"From: Alex <alex@example.com>\r\nSubject: Project sync\r\nMessage-ID: <m101@test>\r\n\r\nReady"
                    if uid_str == "101"
                    else b"From: Promo <promo@store.com>\r\nSubject: Big Sale\r\nMessage-ID: <m102@test>\r\n\r\nBuy"
                )
                return ("OK", [(b"1 (BODY[] {100})", raw)])
            return ("NO", [])

        def logout(self):
            return ("BYE", [])

    watcher = GmailWatcher()
    monkeypatch.setattr(watcher, "_ensure_imap", lambda *_a: FakeImap())

    # Initial baseline scan captures UID 100
    assert watcher._poll_imap("me@gmail.com", "pass", primary_only=True) == []
    # Next poll: UID 101 (Primary) delivered, UID 102 (Promotions) filtered out, cursor advances past 102
    res = watcher._poll_imap("me@gmail.com", "pass", primary_only=True)
    assert len(res) == 1
    assert res[0]["title"] == "Project sync"
    assert watcher._last_imap_uid == 102

    # 3. API toggle controls gmail_primary_only setting live
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    client = TestClient(app)

    s0 = client.get("/alerts/watchers").json()
    assert s0["gmail"]["primary_only"] is True
    s1 = client.post("/alerts/watchers/config", json={"gmail_primary_only": False}).json()
    assert s1["gmail"]["primary_only"] is False
    s2 = client.post("/alerts/watchers/config", json={"gmail_primary_only": True}).json()
    assert s2["gmail"]["primary_only"] is True


def test_wake_word_stop_during_boot_releases_mic_and_caps_ambient():
    import numpy as np
    from backend.wake_word import WakeWordListener

    listener = WakeWordListener(on_wake=lambda _p: None)
    listener.enabled = True

    # Even if loud 2500-RMS chunks arrive during initial calibration, ambient caps cleanly at <=950
    loud = np.full((1280,), 2500, dtype=np.int16)
    for i in range(12):
        listener._process_chunk(loud, 1.0 + i * 0.08)
    assert listener._ambient_rms <= 950.0

    # Simulating stop() called mid-init: start() must NOT open an InputStream once stopped
    listener._init_openwakeword = lambda: listener.stop()
    assert listener.start() is False
    assert listener.enabled is False
    assert listener._stream is None


def test_voice_presets_endpoint_and_wake_default_off(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    assert settings.wake_word_enabled is False

    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    client = TestClient(app)
    res = client.get("/voice/voices")
    assert res.status_code == 200
    data = res.json()
    ids = [v["id"] for v in data["voices"]]
    assert "en-US-AndrewNeural" in ids
    assert "en-GB-OliverNeural" in ids
    assert data["default_voice"] == "en-US-AndrewNeural"


def test_soft_wake_chime_amplitude_and_punch_hole_wake_indicator():
    import numpy as np
    from backend.tts import build_soft_wake_chime_pcm
    from dynamic_island_win32 import NativeDynamicIsland

    # Soft wake chime: smooth fade-in/out to 0 at ends (zero click) and low <=4% peak volume
    pcm = build_soft_wake_chime_pcm(sample_rate=44100, channels=2)
    assert pcm.ndim == 2 and pcm.shape[1] == 2
    assert int(np.max(np.abs(pcm))) <= 1400
    assert int(np.max(np.abs(pcm[:8]))) <= 20
    assert int(np.max(np.abs(pcm[-8:]))) <= 20

    # Punch-Hole accepts wake_enabled + right-click on_wake_toggle callback cleanly
    toggled = []
    island = NativeDynamicIsland(
        on_wake_toggle=lambda: toggled.append(True),
        wake_enabled=True,
    )
    island.set_compact(True, animate=False)
    assert island.compact is True
    assert island.wake_enabled is True
    island._render_bitmap()
    assert list(island._hit_boxes.keys()) == ["logo"]

















