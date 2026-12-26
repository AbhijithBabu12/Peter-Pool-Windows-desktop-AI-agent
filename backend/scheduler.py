from __future__ import annotations

from datetime import datetime
import logging
import threading
from typing import Any, Callable

from backend.database.db import Database
from backend.tools.notifications import send_windows_notification
from backend.tools.reminders import pop_due_reminders

logger = logging.getLogger(__name__)


class ReminderScheduler:
    """Lightweight background poller that fires Windows notifications for due SQLite reminders."""

    def __init__(
        self,
        db: Database,
        interval_seconds: float = 5.0,
        notifier: Callable[[str, str], dict[str, Any]] = send_windows_notification,
    ) -> None:
        self.db = db
        self.interval_seconds = interval_seconds
        self.notifier = notifier
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._next_seq: int = 1
        self.paused: bool = False
        self.recent_notifications: list[dict[str, Any]] = []

    def check_once(self) -> list[dict[str, Any]]:
        """Check SQLite for due reminders and dispatch notifications without calling the LLM."""
        if self.paused:
            return []
        due_items = pop_due_reminders(self.db)
        for item in due_items:
            result = self.notifier("Desktop Agent Reminder", item["title"])
            now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
            with self._lock:
                seq = self._next_seq
                self._next_seq += 1
                record = {
                    **item,
                    "seq": seq,
                    "triggered_at": now_iso,
                    "notification": result,
                }
                self.recent_notifications.append(record)
                if len(self.recent_notifications) > 50:
                    self.recent_notifications = self.recent_notifications[-50:]
        return due_items

    def get_notifications(self, since_seq: int = 0) -> dict[str, Any]:
        """Return recent triggered reminder alerts with seq > since_seq."""
        with self._lock:
            latest_seq = self._next_seq - 1
            items = [n for n in self.recent_notifications if int(n.get("seq", 0)) > since_seq]
        return {"latest_seq": latest_seq, "notifications": items}

    def _run_loop(self) -> None:
        # Check immediately on startup so missed/immediate reminders fire right away.
        try:
            self.check_once()
        except Exception:
            logger.exception("ReminderScheduler initial check failed")
        while not self._stop_event.wait(self.interval_seconds):
            try:
                self.check_once()
            except Exception:
                logger.exception("ReminderScheduler check failed")

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="reminder-scheduler",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
