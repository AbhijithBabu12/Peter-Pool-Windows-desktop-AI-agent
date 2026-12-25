from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from backend.database.db import Database


def _local_now() -> datetime:
    return datetime.now().astimezone()


def parse_remind_at(raw: str, now: datetime | None = None) -> str:
    """Normalize ISO or natural time strings (e.g. '7 PM', 'in 10 minutes', 'tomorrow 9 AM') into ISO-8601."""
    ref = now or _local_now()
    text = raw.strip()
    if not text:
        raise ValueError("Reminder 'remind_at' cannot be empty.")

    # 1. Direct ISO-8601 attempt
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ref.tzinfo)
        return dt.isoformat(timespec="seconds")
    except ValueError:
        pass

    lower = text.lower()

    # 2. Relative offset: "in 10 minutes", "in 2 hours", "in 30 seconds"
    rel = re.match(
        r"^in\s+(\d+)\s+(second|seconds|sec|secs|minute|minutes|min|mins|hour|hours|hr|hrs|day|days)$",
        lower,
    )
    if rel:
        amount = int(rel.group(1))
        unit = rel.group(2)
        if unit.startswith("sec"):
            delta = timedelta(seconds=amount)
        elif unit.startswith("min"):
            delta = timedelta(minutes=amount)
        elif unit.startswith(("hour", "hr")):
            delta = timedelta(hours=amount)
        else:
            delta = timedelta(days=amount)
        return (ref + delta).isoformat(timespec="seconds")

    # 3. Day prefix + time or named part of day
    day_offset = 0
    if "tomorrow" in lower:
        day_offset = 1
        lower = lower.replace("tomorrow", "").replace("at", "").strip()
    elif "today" in lower:
        lower = lower.replace("today", "").replace("at", "").strip()

    named_times = {
        "morning": (9, 0),
        "afternoon": (14, 0),
        "evening": (18, 0),
        "night": (21, 0),
    }
    if lower in named_times:
        hour, minute = named_times[lower]
        target = (ref + timedelta(days=day_offset)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if day_offset == 0 and target <= ref:
            target += timedelta(days=1)
        return target.isoformat(timespec="seconds")

    # 4. Time of day: "7 PM", "7:30 pm", "19:00"
    tm = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", lower)
    if tm:
        hour = int(tm.group(1))
        minute = int(tm.group(2) or 0)
        ampm = tm.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            target = (ref + timedelta(days=day_offset)).replace(
                hour=hour, minute=minute, second=0, microsecond=0
            )
            if day_offset == 0 and target <= ref:
                target += timedelta(days=1)
            return target.isoformat(timespec="seconds")

    raise ValueError(
        f"Could not understand reminder time '{raw}'. Try ISO format (2026-12-25T19:00:00), '7 PM', 'tomorrow 9 AM', or 'in 15 minutes'."
    )


def create_reminder(db: Database, title: str, remind_at: str) -> dict[str, Any]:
    clean_title = title.strip()[:200]
    if not clean_title:
        raise ValueError("Reminder 'title' is required.")

    normalized_time = parse_remind_at(remind_at)
    now_iso = _local_now().isoformat(timespec="seconds")
    with db.session() as conn:
        cursor = conn.execute(
            "INSERT INTO reminders (title, remind_at, status, created_at) VALUES (?, ?, 'pending', ?)",
            (clean_title, normalized_time, now_iso),
        )
        reminder_id = int(cursor.lastrowid)
    return {
        "id": reminder_id,
        "title": clean_title,
        "remind_at": normalized_time,
        "status": "pending",
    }


def list_reminders(db: Database, status: str | None = None) -> dict[str, Any]:
    with db.session() as conn:
        if status:
            rows = conn.execute(
                "SELECT id, title, remind_at, status, created_at FROM reminders WHERE status = ? ORDER BY remind_at ASC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, title, remind_at, status, created_at FROM reminders ORDER BY remind_at ASC"
            ).fetchall()
    return {"reminders": [dict(r) for r in rows]}


def cancel_reminder(db: Database, reminder_id: int) -> dict[str, Any]:
    with db.session() as conn:
        cursor = conn.execute(
            "UPDATE reminders SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
            (reminder_id,),
        )
        updated = cursor.rowcount > 0
    return {"id": reminder_id, "cancelled": updated}


def pop_due_reminders(db: Database, now: datetime | None = None) -> list[dict[str, Any]]:
    """Find pending reminders whose remind_at <= now and mark them triggered."""
    ref = now or _local_now()
    due: list[dict[str, Any]] = []
    with db.session() as conn:
        rows = conn.execute(
            "SELECT id, title, remind_at, status, created_at FROM reminders WHERE status = 'pending'"
        ).fetchall()
        for row in rows:
            try:
                due_dt = datetime.fromisoformat(row["remind_at"])
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=ref.tzinfo)
            except ValueError:
                continue
            if due_dt <= ref:
                conn.execute(
                    "UPDATE reminders SET status = 'triggered' WHERE id = ?",
                    (row["id"],),
                )
                item = dict(row)
                item["status"] = "triggered"
                due.append(item)
    return due
