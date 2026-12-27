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


def test_keyboard_validation_blocks_unsafe_input():
    with pytest.raises(ValueError, match="not allowed"):
        keyboard.press_hotkey("win+r")
    with pytest.raises(ValueError, match="not allowed"):
        keyboard.press_hotkey("alt+f4")
    with pytest.raises(ValueError, match="empty"):
        keyboard.type_text("")
    with pytest.raises(ValueError, match="maximum length"):
        keyboard.type_text("a" * (keyboard.MAX_TYPE_CHARS + 1))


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


def test_expanded_apps_browser_desktop_spotify_whatsapp_fast_paths(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import applications, browser, desktop, spotify_actions, whatsapp_actions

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
    monkeypatch.setattr(spotify_actions, "play_spotify", lambda query="": (launched.append(("spotify", query)) or {"application": "Spotify", "query": query}))
    monkeypatch.setattr(whatsapp_actions, "send_whatsapp_message", lambda contact, message, send=True: (launched.append(("whatsapp", (contact, message, send))) or {"application": "WhatsApp", "contact": contact, "message": message, "sent": send}))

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


def test_session_active_app_memory_youtube_and_spotify(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import applications, browser, desktop, spotify_actions

    events: list[tuple] = []
    monkeypatch.setattr(browser, "open_url", lambda url: (events.append(("open_url", url)) or {"url": url, "opened": True}))
    monkeypatch.setattr(browser, "play_youtube", lambda query: (events.append(("play_youtube", query)) or {"query": query, "url": f"https://www.youtube.com/watch?v=abc123&autoplay=1", "auto_play": True}))
    monkeypatch.setattr(applications, "open_application", lambda application: (events.append(("open_app", application)) or {"application": application, "status": "launched"}))
    monkeypatch.setattr(spotify_actions, "play_spotify", lambda query="": (events.append(("play_spotify", query)) or {"application": "Spotify", "query": query}))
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
    from backend.tools import keyboard, spotify_actions

    opened_uris: list[str] = []
    clicked: list[tuple[int, str]] = []

    monkeypatch.setattr(spotify_actions.os, "startfile", lambda uri: opened_uris.append(uri))
    monkeypatch.setattr(spotify_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(spotify_actions, "_find_spotify_hwnd", lambda: 4242)
    monkeypatch.setattr(
        spotify_actions,
        "_click_spotify_play_button",
        lambda hwnd, q: (clicked.append((hwnd, q)) or True),
    )

    res = spotify_actions.play_spotify("Binding+Nights")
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
    from backend.tools import app_actions, keyboard, spotify_actions

    # Phonetic fuzzy score recognizes typos like 'unne kanathe' vs 'Unnai Kaanadhu Naan'
    score_exact = app_actions._fuzzy_text_score("unne kanathe", "Rasathi Unne Kanathe Nenj")
    score_phonetic = app_actions._fuzzy_text_score("unne kanathe", "Unnai Kaanadhu Naan")
    score_unrelated = app_actions._fuzzy_text_score("unne kanathe", "Bohemian Rhapsody")
    assert score_exact > score_unrelated
    assert score_phonetic > score_unrelated

    monkeypatch.setattr(spotify_actions.os, "startfile", lambda _uri: None)
    monkeypatch.setattr(spotify_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(spotify_actions, "_find_spotify_hwnd", lambda: 4242)
    monkeypatch.setattr(spotify_actions, "_click_spotify_play_button", lambda _h, _q: False)

    with pytest.raises(RuntimeError, match="could not confirm playback started"):
        spotify_actions.play_spotify("unne kanathe")


def test_whatsapp_blocks_unknown_contact_and_sends_verified_contact(monkeypatch):
    from backend.tools import app_actions, keyboard, whatsapp_actions

    # Contact matching rejects non-existent contacts strictly
    assert app_actions._contact_name_matches("arun ramesh", "Arun Ramesh") is True
    assert app_actions._contact_name_matches("arun ramesh", "Arun") is False
    assert app_actions._contact_name_matches("arun ramesh", "Jishnu") is False

    typed: list[str] = []
    pressed: list[str] = []

    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(whatsapp_actions, "_find_whatsapp_hwnd", lambda: 999)
    monkeypatch.setattr(keyboard, "type_text", lambda text, **kw: typed.append(text) or {"typed_chars": len(text)})
    monkeypatch.setattr(keyboard, "press_hotkey", lambda key: pressed.append(key) or {"hotkey": key})

    def _not_found(_hwnd, contact):
        raise ValueError(f"Contact '{contact}' was not found in WhatsApp. No message was sent.")

    monkeypatch.setattr(whatsapp_actions, "_verify_and_select_whatsapp_contact", _not_found)

    with pytest.raises(ValueError, match="not found in WhatsApp"):
        whatsapp_actions.send_whatsapp_message("arun ramesh", "Hello there", send=True)

    # Search typed contact, aborted on esc, and NEVER typed or sent message body!
    assert typed == ["arun ramesh"]
    assert "esc" in pressed
    assert "Hello there" not in typed

    typed.clear()
    pressed.clear()
    monkeypatch.setattr(whatsapp_actions, "_verify_and_select_whatsapp_contact", lambda _h, _c: "Mom")
    res = whatsapp_actions.send_whatsapp_message("Mom", "On my way", send=True)
    assert res["sent"] is True
    assert res["contact"] == "Mom"
    assert "On my way" in typed
    assert "enter" in pressed


def test_smart_media_query_typo_refinement(isolated_env, monkeypatch):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))

    from backend.tools import spotify_actions

    played: list[str] = []
    monkeypatch.setattr(
        spotify_actions,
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
    from backend.tools import keyboard, spotify_actions

    calls: list[str] = []
    monkeypatch.setattr(spotify_actions.os, "startfile", lambda uri: calls.append(f"uri:{uri}"))
    monkeypatch.setattr(spotify_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(spotify_actions, "_find_spotify_hwnd", lambda: 777)

    attempt_state = {"count": 0}

    def _fake_play(hwnd, query):
        attempt_state["count"] += 1
        # Simulate spotify:search URI spinning until _search_in_spotify_ui runs
        return attempt_state["count"] >= 3

    monkeypatch.setattr(spotify_actions, "_click_spotify_play_button", _fake_play)
    monkeypatch.setattr(
        spotify_actions,
        "_search_in_spotify_ui",
        lambda hwnd, query: (calls.append(f"ui_search:{query}") or True),
    )

    res = spotify_actions.play_spotify("vathi raid")
    assert res["auto_play"] is True
    assert "ui_search:vathi raid" in calls


def test_whatsapp_uia_retry_recovers_and_clicks_contact(monkeypatch):
    from backend.tools import app_actions, keyboard, whatsapp_actions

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

    monkeypatch.setattr(whatsapp_actions, "_probe_whatsapp_sidebar", _flaky_probe)
    monkeypatch.setattr(whatsapp_actions.time, "sleep", lambda _s: None)
    monkeypatch.setattr(keyboard, "focus_window", lambda *a, **kw: True)
    monkeypatch.setattr(whatsapp_actions, "win32_click", lambda x, y: clicks.append((x, y)))

    matched = whatsapp_actions._verify_and_select_whatsapp_contact(12345, "abid")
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

    from backend.tools import app_actions, screen, whatsapp_actions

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
        whatsapp_actions,
        "select_whatsapp_message",
        lambda message_text="", contact="": (
            actions_seen.append(("select", message_text, contact))
            or {"application": "WhatsApp", "selected": True, "mode": "Select", "message": "hi"}
        ),
    )
    monkeypatch.setattr(
        whatsapp_actions,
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

    from backend.tools import desktop, screen, uia_helpers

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
    monkeypatch.setattr(uia_helpers, "win32_click", lambda x, y: clicks.append((x, y)))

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



def test_vision_analyze_ocr_endpoint_and_island_drop_filter(isolated_env, monkeypatch):
    import io
    from PIL import Image
    from backend.tools import screen
    from dynamic_island_win32 import IMAGE_DROP_EXTS, NativeDynamicIsland

    _, workspace, db_path = isolated_env
    settings = Settings(
        _env_file=None,
        DB_PATH=str(db_path),
        ALLOWED_DIRECTORIES=str(workspace),
        GOOGLE_AI_STUDIO_API_KEY="fake-gem-key",
    )

    buf = io.BytesIO()
    Image.new("RGB", (120, 80), color=(24, 24, 28)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    class FakeVisionCompletions:
        def create(self, **kwargs):
            content_parts = kwargs["messages"][1]["content"]
            assert any(p.get("type") == "image_url" for p in content_parts)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="**Extracted Text:**\nInvoice #4021\nTotal: $49.00")
                    )
                ]
            )

    monkeypatch.setattr(screen, "get_settings", lambda: settings)
    monkeypatch.setattr(
        screen,
        "OpenAI",
        lambda **kw: SimpleNamespace(chat=SimpleNamespace(completions=FakeVisionCompletions())),
    )

    client = TestClient(create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False))
    resp = client.post(
        "/vision/analyze",
        data={"prompt": "", "mode": "auto"},
        files={"image": ("receipt.png", png_bytes, "image/png")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "**" not in body["reply"]
    assert "Invoice #4021" in body["reply"]
    assert body["model_used"] == "gemini · gemini-3-flash-preview"
    assert body["width"] == 120 and body["height"] == 80
    assert isinstance(body["conversation_id"], int)

    # Conversation memory persisted the OCR turn so follow-ups know about it
    hist = client.get(f"/conversations/{body['conversation_id']}/messages").json()["messages"]
    assert any("[Image: receipt.png]" in m["content"] for m in hist)
    assert any("Invoice #4021" in m["content"] for m in hist)

    # Island/Punch-Hole file drop filter accepts image extensions cleanly
    assert {".png", ".jpg", ".jpeg", ".webp"}.issubset(IMAGE_DROP_EXTS)
    dropped: list[str] = []
    island = NativeDynamicIsland(on_file_drop=lambda p: dropped.append(p))
    assert island.on_file_drop is not None
