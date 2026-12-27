from __future__ import annotations

from typing import Any, Callable

from backend.agent.executor import StepResult


def _fmt_sys(out: dict[str, Any]) -> str:
    bits = []
    if "battery_percent" in out:
        plugged = " (charging)" if out.get("power_plugged") else ""
        bits.append(f"battery is {out['battery_percent']}%{plugged}")
    if "ram_used_percent" in out:
        bits.append(
            f"RAM is {out['ram_used_percent']}% used ({out.get('ram_available_gb')} GB free)"
        )
    if "disk_free_gb" in out:
        bits.append(f"{out['disk_free_gb']} GB disk free")
    return "System status: " + ", ".join(bits) + "." if bits else "Checked system info."


def _fmt_open_app(out: dict[str, Any]) -> str:
    prof = out.get("profile_name")
    if prof:
        return f"Opened {out.get('application', 'Google Chrome')} (profile: {prof})."
    return f"Opened {out.get('application', 'application')}."


def _fmt_list_files(out: dict[str, Any]) -> str:
    entries = out.get("entries", [])
    names = ", ".join(e["name"] for e in entries[:15]) or "(empty)"
    return f"Files in {out.get('path')}: {names}"


def _fmt_search_files(out: dict[str, Any]) -> str:
    matches = out.get("matches", [])
    if not matches:
        return f"No files matched '{out.get('query')}'."
    lines = [f"- {m['name']} ({m['path']})" for m in matches[:8]]
    return "Matches:\n" + "\n".join(lines)


def _fmt_list_reminders(out: dict[str, Any]) -> str:
    items = out.get("reminders", [])
    if not items:
        return "You have no reminders."
    lines = [f"- {r['title']} ({r['remind_at']}, {r['status']})" for r in items[:8]]
    return "Reminders:\n" + "\n".join(lines)


def _fmt_list_alerts(out: dict[str, Any]) -> str:
    items = out.get("alerts", [])
    if not items:
        src = out.get("source", "all")
        return "No unread WhatsApp or Gmail alerts." if src == "all" else f"No unread {src} alerts."
    lines = [f"- [{a['source'].upper()}] {a.get('sender') or a['source']}: {a['title']}" for a in items[:6]]
    return f"Unread alerts ({len(items)}):\n" + "\n".join(lines)


def _fmt_check_alerts(out: dict[str, Any]) -> str:
    items = out.get("alerts", [])
    new_cnt = int(out.get("new_count") or 0)
    if not items:
        return "Checked WhatsApp & Gmail — no unread alerts right now."
    lines = [f"- [{a['source'].upper()}] {a.get('sender') or a['source']}: {a['title']}" for a in items[:6]]
    prefix = f"Found {new_cnt} new alert(s). " if new_cnt else ""
    return f"{prefix}Unread alerts ({len(items)}):\n" + "\n".join(lines)


def _fmt_spotify(out: dict[str, Any]) -> str:
    q = out.get("query")
    if not q:
        return "Toggled Spotify playback."
    return f"Playing '{q}' on Spotify." if out.get("auto_play") else f"Opened Spotify search for '{q}'."


_FORMATTERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "get_current_time": lambda out: f"It is {out.get('time')} on {out.get('weekday')}, {out.get('date')}.",
    "get_system_info": _fmt_sys,
    "open_application": _fmt_open_app,
    "open_chrome_profile": lambda out: f"Opened Chrome profile '{out.get('profile_name') or out.get('profile_directory') or 'profile'}'.",
    "close_application": lambda out: (
        f"Closed {out.get('application', 'application')}."
        if out.get("closed")
        else f"{out.get('application', 'application')} was not running."
    ),
    "type_text": lambda out: f"Typed {out.get('typed_chars', 0)} characters.",
    "press_hotkey": lambda out: f"Pressed {out.get('hotkey')}.",
    "create_folder": lambda out: f"Created folder {out.get('path')}.",
    "open_folder": lambda out: f"Opened folder {out.get('path')}.",
    "play_local_media": lambda out: f"Playing '{out.get('file')}' from {out.get('folder')} ({out.get('player', 'player')}).",
    "create_file": lambda out: f"Saved {out.get('path')} ({out.get('bytes_written', 0)} bytes).",
    "write_file": lambda out: f"Saved {out.get('path')} ({out.get('bytes_written', 0)} bytes).",
    "read_file": lambda out: f"Contents of {out.get('path')}:\n{out.get('content', '')}",
    "list_files": _fmt_list_files,
    "search_files": _fmt_search_files,
    "create_reminder": lambda out: f"Reminder set: '{out.get('title')}' for {out.get('remind_at')}.",
    "list_reminders": _fmt_list_reminders,
    "cancel_reminder": lambda out: (
        f"Cancelled reminder #{out.get('id')}."
        if out.get("cancelled")
        else f"No pending reminder #{out.get('id')} found."
    ),
    "list_alerts": _fmt_list_alerts,
    "check_alerts_now": _fmt_check_alerts,
    "add_alert_rule": lambda out: (
        f"Saved {out.get('rule', {}).get('rule_type')} rule for "
        f"{out.get('rule', {}).get('source')}: '{out.get('rule', {}).get('pattern')}'."
    ),
    "mark_alerts_read": lambda out: f"Marked {out.get('marked_read', 0)} alert(s) as read.",
    "list_known_apps": lambda out: (
        f"Available apps ({len(out.get('builtin', []))} built-in, {len(out.get('start_menu', []))} Start Menu): "
        + ", ".join((out.get("builtin", []) + out.get("start_menu", []))[:18])
    ),
    "open_url": lambda out: f"Opened {out.get('url')} in {out.get('browser') or 'browser'}.",
    "web_search": lambda out: f"Searched {out.get('engine')} for '{out.get('query')}'.",
    "play_youtube": lambda out: (
        f"Playing '{out.get('query')}' on YouTube ({out.get('url')})."
        if out.get("auto_play")
        else f"Opened YouTube for '{out.get('query')}'."
    ),
    "media_control": lambda out: f"Media control: {out.get('action')} ({out.get('method', 'ok')}).",
    "play_spotify": _fmt_spotify,
    "send_whatsapp_message": lambda out: f"{'Sent' if out.get('sent') else 'Drafted'} WhatsApp message to {out.get('contact')}.",
    "select_whatsapp_message": lambda out: f"Selected WhatsApp message: {out.get('message', '')[:100]}",
    "delete_whatsapp_message": lambda out: f"Deleted WhatsApp message ({out.get('scope', 'deleted')}): {out.get('message', '')[:100]}",
    "switch_window": lambda out: (
        f"Switched to '{out.get('title')}'."
        if out.get("focused")
        else f"No open window matched '{out.get('title')}'."
    ),
    "take_screenshot": lambda out: f"Saved screenshot to {out.get('path')} ({out.get('width')}x{out.get('height')}).",
    "read_screen": lambda out: str(out.get("summary") or "Read active screen."),
    "click_screen_element": lambda out: f"Clicked '{out.get('clicked')}' in {out.get('window_title') or 'active window'}.",
    "get_clipboard": lambda out: (
        f"Clipboard ({out.get('length', 0)} chars): {out.get('text', '')}"
        if out.get("text")
        else "Clipboard is empty."
    ),
    "set_clipboard": lambda out: f"Copied {out.get('copied_chars', 0)} characters to clipboard.",
}


def format_step_reply(steps: list[StepResult]) -> str:
    """Format deterministic, accurate natural-language replies from tool outputs."""
    parts: list[str] = []
    for step in steps:
        out = step.output if isinstance(step.output, dict) else {"result": step.output}
        if step.status == "blocked":
            parts.append(f"Blocked {step.tool}: {out.get('error', 'permission denied')}")
            continue
        if step.status == "error":
            parts.append(f"Failed {step.tool}: {out.get('error', 'execution error')}")
            continue
        formatter = _FORMATTERS.get(step.tool)
        parts.append(formatter(out) if formatter else f"Completed {step.tool}.")

    return " ".join(parts) if all("\n" not in p for p in parts) else "\n".join(parts)
