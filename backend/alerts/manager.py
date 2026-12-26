from __future__ import annotations

import logging
import threading
import time
from typing import Any

from backend.alerts.gmail_watcher import GmailWatcher
from backend.alerts.hub import AlertHub
from backend.alerts.whatsapp_watcher import WhatsAppWatcher
from backend.alerts.win_toast_watcher import WinToastWatcher
from backend.tools.notifications import is_windows_toast_enabled

logger = logging.getLogger(__name__)


class AlertManager:
    """Coordinates WhatsApp, Gmail, and Windows notification watchers in one lightweight thread."""

    def __init__(
        self,
        hub: AlertHub,
        win_watcher: WinToastWatcher | None = None,
        whatsapp_watcher: WhatsAppWatcher | None = None,
        gmail_watcher: GmailWatcher | None = None,
    ) -> None:
        self.hub = hub
        self.win_watcher = win_watcher or WinToastWatcher()
        self.whatsapp_watcher = whatsapp_watcher or WhatsAppWatcher()
        self.gmail_watcher = gmail_watcher or GmailWatcher(settings=hub.settings)
        self.paused: bool = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_win_poll: float = 0.0
        self._last_wa_poll: float = 0.0
        self._last_gmail_poll: float = 0.0

    def _ingest_events(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        saved: list[dict[str, Any]] = []
        for ev in events:
            item = self.hub.ingest_alert(
                source=str(ev.get("source") or "system"),
                external_id=str(ev.get("external_id") or ""),
                sender=str(ev.get("sender") or ""),
                title=str(ev.get("title") or ""),
                body=str(ev.get("body") or ""),
            )
            if item is not None:
                saved.append(item)
        return saved

    def check_once(self, force: bool = False) -> list[dict[str, Any]]:
        if self.paused and not force:
            return []

        cfg = self.hub.get_effective_settings()
        now = time.monotonic()
        collected: list[dict[str, Any]] = []

        if cfg["win_toast_enabled"] and (force or now - self._last_win_poll >= 3.0):
            self._last_win_poll = now
            for ev in self.win_watcher.poll():
                src = ev.get("source")
                if (src == "whatsapp" and cfg["whatsapp_enabled"]) or (
                    src == "gmail" and cfg["gmail_enabled"]
                ):
                    collected.append(ev)

        if cfg["whatsapp_enabled"] and (force or now - self._last_wa_poll >= 4.0):
            self._last_wa_poll = now
            collected.extend(self.whatsapp_watcher.poll())

        if cfg["gmail_enabled"] and (force or now - self._last_gmail_poll >= 5.0):
            self._last_gmail_poll = now
            collected.extend(
                self.gmail_watcher.poll(
                    cfg["gmail_email"],
                    cfg["gmail_app_password"],
                    primary_only=cfg["gmail_primary_only"],
                )
            )

        return self._ingest_events(collected)

    def watcher_status(self) -> dict[str, Any]:
        cfg = self.hub.get_effective_settings()
        gmail_stat = self.gmail_watcher.status(
            cfg["gmail_email"],
            cfg["gmail_app_password"],
        )
        return {
            "paused": self.paused,
            "unread_count": self.hub.unread_count(),
            "whatsapp": {
                "enabled": cfg["whatsapp_enabled"],
                "app_running": self.whatsapp_watcher.app_running,
                "app_visible": self.whatsapp_watcher.app_visible,
                "last_error": self.whatsapp_watcher.last_error,
            },
            "gmail": {
                "enabled": cfg["gmail_enabled"],
                "primary_only": cfg["gmail_primary_only"],
                **gmail_stat,
            },
            "win_toast": {
                "enabled": cfg["win_toast_enabled"],
                "os_notifications_enabled": is_windows_toast_enabled(),
                "last_error": self.win_watcher.last_error,
            },
        }

    def _run_loop(self) -> None:
        try:
            self.check_once(force=True)
        except Exception:
            logger.exception("AlertManager initial check failed")
        while not self._stop_event.wait(2.0):
            try:
                self.check_once(force=False)
            except Exception:
                logger.exception("AlertManager check failed")

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="alert-hub-watcher",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.gmail_watcher._close_imap()
