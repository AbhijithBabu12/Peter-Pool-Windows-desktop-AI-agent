"""Resident Windows transparent WebView2 host for Peter Pool's React UI.

Launches the exact React UI (`SpecularButton` Pure Black Dynamic Island +
White & Black Floating Overlay + Amicro Full Console) in a frameless,
transparent Edge WebView2 window with Windows System Tray + Ctrl+Shift+Space.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import threading

import httpx
import webview

from backend.config import get_settings
from backend.tts import DEFAULT_EDGE_VOICE, NeuralSpeaker
from backend.wake_word import WakeWordListener
from dynamic_island_win32 import NativeDynamicIsland
from hud_bridge import API_BASE, HudBridge, _pcm_frames_to_wav_bytes  # noqa: F401
from tray_win32 import WindowsTrayIcon

HOTKEY_ID = 1
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_SPACE = 0x20
WM_HOTKEY = 0x0312


class SkyHudApp:
    """Hosts the pure Win32 Dynamic Island pill + native WebView2 Overlay/Console + Tray."""

    def __init__(self) -> None:
        self._set_app_user_model_id()
        self._reminder_stop = threading.Event()
        self._last_reminder_seq = 0
        self._last_alert_seq = 0
        self._island_popup_timer: threading.Timer | None = None
        self._island_popup_lock = threading.Lock()
        settings = get_settings()
        tts_voice = str(getattr(settings, "tts_voice", "") or DEFAULT_EDGE_VOICE)
        wake_enabled = bool(getattr(settings, "wake_word_enabled", False))
        wake_model = str(getattr(settings, "wake_whisper_model", "base.en") or "base.en")
        self.bridge = HudBridge(tts_voice=tts_voice, wake_enabled=wake_enabled)
        self.speaker = NeuralSpeaker(
            voice=tts_voice,
            on_state_change=self.bridge._on_speaker_state,
        )
        self.waker = WakeWordListener(
            on_wake=self.bridge._on_wake_triggered,
            on_barge_in=self.bridge._on_barge_in_triggered,
            is_tts_speaking=lambda: self.speaker.is_speaking,
            tts_started_at=lambda: self.speaker.started_at,
            whisper_model=wake_model,
        )
        self.island = NativeDynamicIsland(
            on_new_chat=self.bridge.open_new_chat_overlay,
            on_voice=self.bridge.toggle_native_voice,
            on_overlay=lambda: self.bridge.show_mode("hud"),
            on_close=self.bridge.hide_to_tray,
            on_wake_toggle=self.bridge.toggle_wake_word,
            on_file_drop=self.bridge.handle_dropped_image,
            wake_enabled=wake_enabled,
        )

        sw, _sh = self.bridge._screen_size()
        w, h = 560, 274
        x = max(0, (sw - w) // 2)
        self.window = webview.create_window(
            "Peter Pool",
            url=f"{API_BASE}/?mode=hud&transparent=1",
            js_api=self.bridge,
            width=w,
            height=h,
            x=x,
            y=28,
            min_size=(200, 120),
            hidden=True,
            frameless=True,
            shadow=True,
            transparent=False,
            background_color="#0b0b0b",
            on_top=True,
            easy_drag=False,
            resizable=False,
        )
        self.bridge.attach(self.window, self.island, self.speaker, self.waker)

        self.tray = WindowsTrayIcon(
            on_island=lambda: self.bridge.show_mode("mini"),
            on_overlay=lambda: self.bridge.show_mode("hud"),
            on_console=lambda: self.bridge.show_mode("console"),
            on_quit=self.quit_app,
            on_toggle_wake=self.bridge.toggle_wake_word,
            get_wake_enabled=lambda: self.bridge._wake_enabled,
        )

    def _set_app_user_model_id(self) -> None:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PeterPool.DesktopAgent.1")
        except Exception:
            pass

    def quit_app(self) -> None:
        self._reminder_stop.set()
        with self._island_popup_lock:
            if self._island_popup_timer is not None:
                self._island_popup_timer.cancel()
                self._island_popup_timer = None
        self.waker.stop()
        self.speaker.stop()
        self.bridge._stop_stream()
        self.island.stop()
        self.tray.stop()
        try:
            self.window.destroy()
        except Exception:
            pass

    def _show_island_notification(self, text: str) -> None:
        """Pop the Dynamic Island outside any active window without stealing focus."""
        self.island.set_state(status_text=text)
        self.island.show()
        with self._island_popup_lock:
            if self._island_popup_timer is not None:
                self._island_popup_timer.cancel()
                self._island_popup_timer = None
            if self.bridge.mode != "mini" and not self.bridge.hidden:
                def _auto_tuck() -> None:
                    if self.bridge.mode != "mini" and not self.bridge.hidden:
                        self.island.clear_output()
                        self.island.hide()

                t = threading.Timer(10.0, _auto_tuck)
                t.daemon = True
                self._island_popup_timer = t
                t.start()

    def _start_reminder_poller(self) -> None:
        def poll_loop() -> None:
            while not self._reminder_stop.is_set():
                try:
                    with httpx.Client(timeout=3.0) as client:
                        resp = client.get(
                            f"{API_BASE}/reminders/notifications",
                            params={"since": self._last_reminder_seq},
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            items = data.get("notifications") or []
                            latest_seq = int(data.get("latest_seq") or self._last_reminder_seq)
                            if latest_seq > self._last_reminder_seq:
                                self._last_reminder_seq = latest_seq
                            for item in items:
                                title = str(item.get("title") or "Reminder").strip()
                                self.tray.show_balloon("Peter Pool Reminder", title)
                                self._show_island_notification(f"Reminder: {title}")
                                self.bridge._eval_js(
                                    f"window.__peterPoolReminderTriggered?.({json.dumps(item)})"
                                )

                        a_resp = client.get(
                            f"{API_BASE}/alerts/notifications",
                            params={"since": self._last_alert_seq},
                        )
                        if a_resp.status_code == 200:
                            a_data = a_resp.json()
                            a_items = a_data.get("notifications") or []
                            a_latest = int(a_data.get("latest_seq") or self._last_alert_seq)
                            if a_latest > self._last_alert_seq:
                                self._last_alert_seq = a_latest
                            for item in a_items:
                                src = str(item.get("source") or "app")
                                label = "WhatsApp" if src == "whatsapp" else src.title()
                                sender = str(item.get("sender") or label).strip()
                                title = str(item.get("title") or "New alert").strip()
                                summary = f"{label} • {sender}: {title}" if sender.lower() != label.lower() else f"{label}: {title}"
                                self.tray.show_balloon(f"Peter Pool • {label}", f"{sender}: {title}")
                                self._show_island_notification(summary)
                                self.bridge._eval_js(
                                    f"window.__peterPoolAlertTriggered?.({json.dumps(item)})"
                                )
                except Exception:
                    pass
                if self._reminder_stop.wait(1.0):
                    break

        threading.Thread(target=poll_loop, name="hud-notification-poller", daemon=True).start()

    def _start_hotkey_listener(self) -> None:
        def listen() -> None:
            user32 = ctypes.windll.user32
            if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT, VK_SPACE):
                return
            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                    if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                        self.bridge.toggle_from_hotkey()
            finally:
                user32.UnregisterHotKey(None, HOTKEY_ID)

        threading.Thread(target=listen, daemon=True).start()

    def run(self) -> None:
        self.tray.start()
        self.island.start(initially_visible=True)
        if self.bridge._wake_enabled:
            def _boot_waker() -> None:
                ok = self.waker.start()
                if not ok and self.bridge._wake_enabled:
                    self.bridge._wake_enabled = False
                self.bridge._eval_js(
                    f"window.__peterPoolWakeState?.({json.dumps(self.bridge._wake_enabled)}, {json.dumps(self.waker.last_error)})"
                )

            threading.Thread(target=_boot_waker, name="wake-word-init", daemon=True).start()
        self._start_hotkey_listener()
        self._start_reminder_poller()

        def _on_started() -> None:
            self.bridge._run_on_ui(self.bridge._apply_current_window_icon)

        webview.start(
            _on_started,
            gui="edgechromium",
        )
        self._reminder_stop.set()
        self.waker.stop()
        self.speaker.stop()
        self.island.stop()
        self.tray.stop()


if __name__ == "__main__":
    SkyHudApp().run()
