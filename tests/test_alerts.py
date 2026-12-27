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
