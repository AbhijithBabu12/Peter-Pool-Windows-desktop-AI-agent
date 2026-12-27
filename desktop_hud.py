"""Resident Windows transparent WebView2 host for Peter Pool's React UI.

Launches the exact React UI (`SpecularButton` Pure Black Dynamic Island +
White & Black Floating Overlay + Amicro Full Console) in a frameless,
transparent Edge WebView2 window with Windows System Tray + Ctrl+Shift+Space.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import threading
import time
import wave
from ctypes import wintypes
from pathlib import Path

import httpx
import numpy as np
import sounddevice as sd
import webview
import win32api
import win32con
import win32gui

from backend.config import get_settings
from backend.tts import DEFAULT_EDGE_VOICE, NeuralSpeaker, play_soft_wake_chime
from backend.voice import VoiceActivityDetector
from backend.wake_word import WakeWordListener
from dynamic_island_win32 import NativeDynamicIsland


API_BASE = os.getenv("PETER_POOL_API_URL", "http://127.0.0.1:8000").rstrip("/")
ICON_PATH = Path(__file__).resolve().parent / "assests" / "peter_pool.ico"
HOTKEY_ID = 1
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_SPACE = 0x20
WM_HOTKEY = 0x0312
WM_TRAYICON = win32con.WM_USER + 20
WM_WAKEUP_HUD = win32con.WM_USER + 30

SAMPLE_RATE = 16000
MAX_RECORD_SECONDS = 15
VAD_BASE_THRESHOLD = 460.0
VAD_SILENCE_SECONDS = 0.95
VAD_MIN_SPEECH_SECONDS = 0.22
VAD_NO_SPEECH_TIMEOUT = 4.5
LIVE_PARTIAL_INTERVAL = 0.85
LIVE_PARTIAL_MIN_AUDIO_SEC = 0.45


def _pcm_frames_to_wav_bytes(frames: list[np.ndarray], sample_rate: int = SAMPLE_RATE) -> bytes:
    flat = [np.asarray(f, dtype=np.int16).reshape(-1) for f in frames if getattr(f, "size", 0) > 0]
    audio = np.concatenate(flat, axis=0) if flat else np.zeros((0,), dtype=np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio.astype(np.int16).tobytes())
    return buf.getvalue()


def _play_wake_chime() -> None:
    """Soft non-blocking low-volume sine chime confirming hands-free wake detection."""
    threading.Thread(target=play_soft_wake_chime, name="peter-pool-chime", daemon=True).start()


class WindowsTrayIcon:
    """Native Windows System Tray icon using win32gui.Shell_NotifyIcon."""

    def __init__(
        self,
        on_island,
        on_overlay,
        on_console,
        on_quit,
        on_toggle_wake=None,
        get_wake_enabled=None,
    ) -> None:
        self.on_island = on_island
        self.on_overlay = on_overlay
        self.on_console = on_console
        self.on_quit = on_quit
        self.on_toggle_wake = on_toggle_wake
        self.get_wake_enabled = get_wake_enabled
        self.hwnd: int | None = None
        self._hicon: int = 0
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="peter-pool-tray", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        wc = win32gui.WNDCLASS()
        hinst = wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = "PeterPoolTrayWindow"
        wc.lpfnWndProc = self._wnd_proc
        try:
            class_atom = win32gui.RegisterClass(wc)
        except win32gui.error:
            class_atom = "PeterPoolTrayWindow"

        self.hwnd = win32gui.CreateWindow(
            class_atom,
            "PeterPoolTray",
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            hinst,
            None,
        )
        hicon = 0
        if ICON_PATH.is_file():
            try:
                hicon = win32gui.LoadImage(
                    0,
                    str(ICON_PATH),
                    win32con.IMAGE_ICON,
                    0,
                    0,
                    win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE,
                )
            except Exception:
                hicon = 0
        if not hicon:
            hicon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
        self._hicon = hicon

        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        nid = (self.hwnd, 0, flags, WM_TRAYICON, hicon, "Peter Pool — Ctrl+Shift+Space")
        win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, nid)
        win32gui.PumpMessages()

    def show_balloon(self, title: str, message: str) -> None:
        """Display a native System Tray balloon tip for reminders."""
        if not self.hwnd:
            return
        try:
            flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP | win32gui.NIF_INFO
            nid = (
                self.hwnd,
                0,
                flags,
                WM_TRAYICON,
                self._hicon,
                "Peter Pool — Ctrl+Shift+Space",
                message[:250],
                10,
                title[:60],
                win32gui.NIIF_INFO,
            )
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, nid)
        except Exception:
            pass

    def _show_menu(self) -> None:
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1001, "Show Black Dynamic Island")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1002, "Show Floating Overlay (Ctrl+Shift+Space)")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1003, "Open Full Console")
        if self.on_toggle_wake is not None:
            wake_on = bool(self.get_wake_enabled and self.get_wake_enabled())
            win32gui.AppendMenu(
                menu,
                win32con.MF_STRING,
                1005,
                f"Hands-Free Wake Word ('Hey Peter'): {'ON' if wake_on else 'OFF'}",
            )
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1004, "Quit Peter Pool")

        pos = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(self.hwnd)
        win32gui.TrackPopupMenu(
            menu,
            win32con.TPM_LEFTALIGN,
            pos[0],
            pos[1],
            0,
            self.hwnd,
            None,
        )
        win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_WAKEUP_HUD:
            self.on_island()
            return 0
        if msg == WM_TRAYICON:
            if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
                self.on_overlay()
            elif lparam == win32con.WM_RBUTTONUP:
                self._show_menu()
            return 0
        if msg == win32con.WM_COMMAND:
            cmd = win32api.LOWORD(wparam)
            if cmd == 1001:
                self.on_island()
            elif cmd == 1002:
                self.on_overlay()
            elif cmd == 1003:
                self.on_console()
            elif cmd == 1005 and self.on_toggle_wake is not None:
                self.on_toggle_wake()
            elif cmd == 1004:
                self.on_quit()
            return 0
        if msg == win32con.WM_DESTROY:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
            except Exception:
                pass
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)


_BRIDGE_WINDOWS: dict[int, webview.Window] = {}
_BRIDGE_ISLANDS: dict[int, NativeDynamicIsland] = {}
_BRIDGE_SPEAKERS: dict[int, NeuralSpeaker] = {}
_BRIDGE_WAKERS: dict[int, WakeWordListener] = {}

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2


class HudBridge:
    """JS-accessible API bridging React UI mode changes & native microphone to WebView2.

    Note: keep Window / Island / WinForms / Stream objects out of public attributes
    so pywebview's js_api inspector never walks native .NET/COM graphs.
    """

    def __init__(self, tts_voice: str = DEFAULT_EDGE_VOICE, wake_enabled: bool = False) -> None:
        self.mode: str = "mini"
        self.hidden: bool = False
        self._recording = False
        self._stream: sd.InputStream | None = None
        self._audio_frames: list[np.ndarray] = []
        self._timer: threading.Timer | None = None
        self._voice_lock = threading.Lock()
        self._voice_session_id: int = 0
        self._vad: VoiceActivityDetector | None = None
        self._auto_stop_dispatched: bool = False
        self._last_partial: str = ""
        self._last_geom: tuple[str, bool, int] | None = None
        self._hud_content_height: int = 274
        self._island_conv_id: int | None = None
        self._morphing: bool = False
        self._morph_timer: object | None = None
        self._tts_voice: str = tts_voice or DEFAULT_EDGE_VOICE
        self._wake_enabled: bool = bool(wake_enabled)
        self._wake_launching: bool = False
        self._wake_status_timer: threading.Timer | None = None
        self._auto_speak_next: bool = False
        self._voice_output_pref: bool = False

    def _win(self) -> webview.Window | None:
        return _BRIDGE_WINDOWS.get(id(self))

    def _island(self) -> NativeDynamicIsland | None:
        return _BRIDGE_ISLANDS.get(id(self))

    def _speaker(self) -> NeuralSpeaker | None:
        return _BRIDGE_SPEAKERS.get(id(self))

    def _waker(self) -> WakeWordListener | None:
        return _BRIDGE_WAKERS.get(id(self))

    def attach(
        self,
        window: webview.Window,
        island: NativeDynamicIsland | None = None,
        speaker: NeuralSpeaker | None = None,
        waker: WakeWordListener | None = None,
    ) -> None:
        _BRIDGE_WINDOWS[id(self)] = window
        if island is not None:
            _BRIDGE_ISLANDS[id(self)] = island
        if speaker is not None:
            _BRIDGE_SPEAKERS[id(self)] = speaker
        if waker is not None:
            _BRIDGE_WAKERS[id(self)] = waker

    def speak_native(self, text: str, msg_id: str = "__tts__") -> dict[str, object]:
        speaker = self._speaker()
        if speaker is None:
            return {"speaking": False, "error": "Speaker unavailable"}
        started = speaker.speak_async(text, msg_id=msg_id, voice=self._tts_voice)
        return {"speaking": started, "msg_id": msg_id if started else None}

    def stop_speaking_native(self) -> dict[str, object]:
        speaker = self._speaker()
        if speaker is not None:
            speaker.stop()
        return {"speaking": False}

    def set_voice_output_pref(self, enabled: bool) -> dict[str, object]:
        self._voice_output_pref = bool(enabled)
        if not self._voice_output_pref:
            self.stop_speaking_native()
        return {"voice_output": self._voice_output_pref}

    def set_tts_voice(self, voice: str) -> dict[str, object]:
        clean = (voice or "").strip() or DEFAULT_EDGE_VOICE
        self._tts_voice = clean
        speaker = self._speaker()
        if speaker is not None:
            speaker.voice = clean
        return {"tts_voice": self._tts_voice}

    def get_voice_prefs(self) -> dict[str, object]:
        waker = self._waker()
        return {
            "wake_enabled": bool(self._wake_enabled),
            "tts_voice": self._tts_voice,
            "wake_error": waker.last_error if waker else "",
        }

    def toggle_wake_word(self) -> dict[str, object]:
        waker = self._waker()
        self._wake_enabled = not self._wake_enabled
        err = ""
        if waker is not None:
            if self._wake_enabled:
                def _start_bg() -> None:
                    ok = waker.start()
                    if not ok and self._wake_enabled:
                        self._wake_enabled = False
                    island_inner = self._island()
                    if island_inner is not None:
                        island_inner.set_state(wake_enabled=self._wake_enabled)
                    self._eval_js(
                        f"window.__peterPoolWakeState?.({json.dumps(self._wake_enabled)}, {json.dumps(waker.last_error)})"
                    )

                threading.Thread(target=_start_bg, name="wake-word-toggle", daemon=True).start()
            else:
                waker.stop()
        island = self._island()
        if self._wake_status_timer is not None:
            self._wake_status_timer.cancel()
            self._wake_status_timer = None
        if island is not None:
            if not self._recording and not island.running_task:
                toast = "Wake word ON ('Hey Peter' / 'Hi Peter')" if self._wake_enabled else "Wake word OFF"
                island.set_state(
                    wake_enabled=self._wake_enabled,
                    status_text=toast,
                )

                def _clear_wake_toast(expected: str = toast) -> None:
                    isl = self._island()
                    if isl is not None and not self._recording and not isl.running_task and isl.status_text == expected:
                        isl.set_state(status_text="")

                t = threading.Timer(3.0, _clear_wake_toast)
                t.daemon = True
                self._wake_status_timer = t
                t.start()
            else:
                island.set_state(wake_enabled=self._wake_enabled)
        self._eval_js(
            f"window.__peterPoolWakeState?.({json.dumps(self._wake_enabled)}, {json.dumps(err)})"
        )
        return {"wake_enabled": self._wake_enabled, "error": err}

    def _on_speaker_state(self, speaking: bool, msg_id: str | None) -> None:
        self._eval_js(
            f"window.__peterPoolSpeakState?.({json.dumps(speaking)}, {json.dumps(msg_id)})"
        )

    def _on_wake_triggered(self, phrase: str) -> None:
        with self._voice_lock:
            if self._recording or self._wake_launching:
                return
            self._wake_launching = True

        speaker = self._speaker()
        if speaker is not None and speaker.is_speaking:
            speaker.stop()
        island = self._island()
        if island is not None and island.running_task:
            self._wake_launching = False
            return

        waker = self._waker()
        if waker is not None:
            waker.pause_for_capture()

        def _launch_capture() -> None:
            try:
                play_soft_wake_chime()
                time.sleep(0.03)
                if not self._recording:
                    self.toggle_native_voice(auto_speak_reply=True, from_wake=True)
            finally:
                self._wake_launching = False

        threading.Thread(target=_launch_capture, name="wake-start-capture", daemon=True).start()

    def _on_barge_in_triggered(self, seed_frames: list[np.ndarray]) -> None:
        speaker = self._speaker()
        if speaker is not None:
            speaker.stop()
        self._eval_js("window.__peterPoolSpeakState?.(false, null)")
        with self._voice_lock:
            if self._recording or self._wake_launching:
                return
        self.toggle_native_voice(seed_frames=seed_frames, auto_speak_reply=True, from_wake=True)

    def _screen_size(self) -> tuple[int, int]:
        user32 = ctypes.windll.user32
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))

    def _run_on_ui(self, fn) -> None:
        """Marshal WinForms/Win32 operations onto the Form's UI thread via non-blocking BeginInvoke."""
        win = self._win()
        if win is None:
            return
        native = getattr(win, "native", None)
        if native is None:
            return
        try:
            if getattr(native, "IsDisposed", False):
                return
            if getattr(native, "InvokeRequired", False):
                from System import Action

                native.BeginInvoke(Action(fn))
            else:
                fn()
        except Exception:
            pass

    def _set_dwm_corner(self, hwnd: int, preference: int) -> None:
        try:
            val = ctypes.c_int(preference)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(val), ctypes.sizeof(val)
            )
        except Exception:
            pass

    def _apply_window_icon_on_ui(self, native: object, hwnd: int) -> None:
        """Bind assests/peter_pool.ico to the WinForms Form & HWND so the taskbar never shows Python's icon."""
        if not ICON_PATH.is_file():
            return
        try:
            from System.Drawing import Icon

            native.Icon = Icon(str(ICON_PATH))
        except Exception:
            pass
        try:
            ico_str = str(ICON_PATH)
            h_big = win32gui.LoadImage(0, ico_str, win32con.IMAGE_ICON, 32, 32, win32con.LR_LOADFROMFILE)
            h_small = win32gui.LoadImage(0, ico_str, win32con.IMAGE_ICON, 16, 16, win32con.LR_LOADFROMFILE)
            if h_big:
                win32gui.SendMessage(hwnd, win32con.WM_SETICON, win32con.ICON_BIG, h_big)
            if h_small:
                win32gui.SendMessage(hwnd, win32con.WM_SETICON, win32con.ICON_SMALL, h_small)
        except Exception:
            pass

    def _apply_current_window_icon(self) -> None:
        win = self._win()
        native = getattr(win, "native", None) if win else None
        if native is None or getattr(native, "IsDisposed", False):
            return
        hwnd = int(native.Handle.ToInt64())
        if hwnd:
            self._apply_window_icon_on_ui(native, hwnd)

    def _stop_morph_timer_on_ui(self) -> None:
        if self._morph_timer is not None:
            try:
                self._morph_timer.Stop()
                self._morph_timer.Dispose()
            except Exception:
                pass
            self._morph_timer = None
        self._morphing = False

    def _get_work_area_and_scale(self, native: object, hwnd: int) -> tuple[int, int, int, int, float, object, object]:
        try:
            dpi = int(ctypes.windll.user32.GetDpiForWindow(hwnd))
        except Exception:
            dpi = 96
        scale = (dpi / 96.0) if dpi > 0 else 1.0
        try:
            from System.Drawing import Size
            from System.Windows.Forms import FormWindowState, Screen

            wa = Screen.FromHandle(native.Handle).WorkingArea
            native.MinimumSize = Size(0, 0)
            return int(wa.X), int(wa.Y), int(wa.Width), int(wa.Height), scale, FormWindowState, Size
        except Exception:
            sw, sh = self._screen_size()
            return 0, 0, int(sw * scale), int(sh * scale), scale, None, None

    def _island_rect(self, wa_x: int, wa_w: int, scale: float) -> tuple[int, int, int, int]:
        island = self._island()
        if island is not None and island.hwnd:
            try:
                r = win32gui.GetWindowRect(island.hwnd)
                if r[2] > r[0] and r[3] > r[1]:
                    return int(r[0]), int(r[1]), int(r[2] - r[0]), int(r[3] - r[1])
            except Exception:
                pass
        pw = int(round(262 * scale))
        ph = int(round(44 * scale))
        px = wa_x + max(0, (wa_w - pw) // 2)
        py = int(round(12 * scale))
        return px, py, pw, ph

    def _hud_rect(self, wa_x: int, wa_y: int, wa_w: int, scale: float, content_height: int = 0, has_result: bool = False) -> tuple[int, int, int, int]:
        pw = int(round(560 * scale))
        target_h = content_height if content_height > 0 else (380 if has_result else 218)
        target_h = max(180, min(540, int(target_h)))
        ph = int(round(target_h * scale))
        px = wa_x + max(0, (wa_w - pw) // 2)
        py = wa_y + int(round(28 * scale))
        return px, py, pw, ph

    def _set_bounds_on_ui(
        self,
        native: object,
        hwnd: int,
        x: int,
        y: int,
        w: int,
        h: int,
        *,
        top_most: bool,
        rounded: bool,
        FormWindowState: object,
        Size: object,
    ) -> None:
        """Apply exact borderless bounds without WinForms FormWindowState.Maximized offset glitches."""
        if FormWindowState is not None and native.WindowState != FormWindowState.Normal:
            native.WindowState = FormWindowState.Normal
        if Size is not None:
            try:
                native.MinimumSize = Size(0, 0)
                native.MaximumSize = Size(0, 0)
            except Exception:
                pass
        native.TopMost = top_most
        try:
            from System.Drawing import Rectangle

            native.Bounds = Rectangle(int(x), int(y), int(w), int(h))
        except Exception:
            pass
        swp_flags = 0x0004 | 0x0010  # SWP_NOZORDER | SWP_NOACTIVATE
        ctypes.windll.user32.SetWindowPos(hwnd, 0, int(x), int(y), int(w), int(h), swp_flags)
        self._set_dwm_corner(hwnd, DWMWCP_ROUND if rounded else DWMWCP_DONOTROUND)

    def _animate_container_on_ui(
        self,
        target_mode: str,
        prev_mode: str,
        show_window: bool = False,
        content_height: int = 0,
    ) -> None:
        """Cleanly hand off between Win32 Dynamic Island and pre-sized Edge WebView2 without DOM squish."""
        win = self._win()
        native = getattr(win, "native", None) if win else None
        if native is None or getattr(native, "IsDisposed", False):
            return
        hwnd = int(native.Handle.ToInt64())
        if not hwnd:
            return

        self._stop_morph_timer_on_ui()
        wa_x, wa_y, wa_w, wa_h, scale, FormWindowState, Size = self._get_work_area_and_scale(native, hwnd)
        island = self._island()

        if target_mode == "mini":
            if island is not None:
                island.show(animate=True)
            if native.Visible:
                native.Hide()
            # Pre-stage hidden WebView2 back to Overlay bounds so next reveal never flashes Full UI bounds
            dst_x, dst_y, dst_w, dst_h = self._hud_rect(wa_x, wa_y, wa_w, scale, self._hud_content_height)
            self._set_bounds_on_ui(
                native,
                hwnd,
                dst_x,
                dst_y,
                dst_w,
                dst_h,
                top_most=True,
                rounded=True,
                FormWindowState=FormWindowState,
                Size=Size,
            )
            return

        if target_mode == "hud":
            dst_x, dst_y, dst_w, dst_h = self._hud_rect(wa_x, wa_y, wa_w, scale, content_height or self._hud_content_height)
        else:
            dst_x, dst_y, dst_w, dst_h = wa_x, wa_y, wa_w, wa_h

        if island is not None and island.visible:
            island.hide()
        native.ShowInTaskbar = True
        self._apply_window_icon_on_ui(native, hwnd)
        if FormWindowState is not None and native.WindowState == FormWindowState.Minimized:
            native.WindowState = FormWindowState.Normal

        self._set_bounds_on_ui(
            native,
            hwnd,
            dst_x,
            dst_y,
            dst_w,
            dst_h,
            top_most=(target_mode == "hud"),
            rounded=(target_mode != "console"),
            FormWindowState=FormWindowState,
            Size=Size,
        )

        if show_window or not native.Visible:
            native.Show()
            native.Activate()

    def _apply_geometry_on_ui(
        self,
        mode: str,
        has_result: bool = False,
        show_window: bool = False,
        content_height: int = 0,
    ) -> None:
        win = self._win()
        native = getattr(win, "native", None) if win else None
        if native is None or getattr(native, "IsDisposed", False):
            return

        hwnd = int(native.Handle.ToInt64())
        if not hwnd:
            return

        wa_x, wa_y, wa_w, wa_h, scale, FormWindowState, Size = self._get_work_area_and_scale(native, hwnd)

        if mode == "mini":
            if native.Visible:
                native.Hide()
            px, py, pw, ph = self._hud_rect(wa_x, wa_y, wa_w, scale, self._hud_content_height)
            self._set_bounds_on_ui(
                native,
                hwnd,
                px,
                py,
                pw,
                ph,
                top_most=True,
                rounded=True,
                FormWindowState=FormWindowState,
                Size=Size,
            )
            return

        if show_window:
            native.ShowInTaskbar = True
            if FormWindowState is not None and native.WindowState == FormWindowState.Minimized:
                native.WindowState = FormWindowState.Normal

        if mode == "console":
            native.ShowInTaskbar = True
            self._set_bounds_on_ui(
                native,
                hwnd,
                wa_x,
                wa_y,
                wa_w,
                wa_h,
                top_most=False,
                rounded=False,
                FormWindowState=FormWindowState,
                Size=Size,
            )
            if show_window:
                native.Show()
                native.Activate()
            return

        native.ShowInTaskbar = True
        px, py, pw, ph = self._hud_rect(wa_x, wa_y, wa_w, scale, content_height, has_result)
        self._set_bounds_on_ui(
            native,
            hwnd,
            px,
            py,
            pw,
            ph,
            top_most=True,
            rounded=True,
            FormWindowState=FormWindowState,
            Size=Size,
        )
        if show_window:
            native.Show()
            native.Activate()

    def _eval_js(self, script: str) -> None:
        win = self._win()
        if win is None:
            return
        try:
            win.evaluate_js(script)
        except Exception:
            pass

    def set_hud_height(self, height: int) -> None:
        clamped = max(180, min(540, int(height)))
        self._hud_content_height = clamped
        if self.mode != "hud" or self.hidden or self._morphing:
            return
        if self._last_geom == ("hud", False, clamped):
            return
        self._last_geom = ("hud", False, clamped)
        self._run_on_ui(
            lambda: self._apply_geometry_on_ui("hud", False, show_window=False, content_height=clamped)
        )

    def set_mode(self, mode: str, has_result: bool = False, content_height: int = 0) -> None:
        if mode == "hud" and content_height > 0:
            self._hud_content_height = max(180, min(540, int(content_height)))

        # Ignore initial background pre-warm resize calls while Dynamic Island is active
        if self.mode == "mini" and mode == "hud":
            return

        if mode == "mini":
            if self.mode != "mini":
                self.show_mode("mini")
            return

        prev = self.mode
        if self.hidden:
            return

        if mode != prev:
            self.mode = mode
            eff_h = self._hud_content_height if mode == "hud" else 0
            self._last_geom = (mode, False, eff_h)
            self._run_on_ui(lambda: self._animate_container_on_ui(mode, prev, show_window=False, content_height=eff_h))
            return

        eff_h = self._hud_content_height if mode == "hud" else 0
        geom_key = (mode, bool(has_result) if (mode == "hud" and eff_h == 0) else False, eff_h)
        if geom_key == self._last_geom or self._morphing:
            return
        self._last_geom = geom_key
        self._run_on_ui(
            lambda: self._apply_geometry_on_ui(mode, bool(has_result), show_window=False, content_height=eff_h)
        )

    def show_mode(self, mode: str) -> None:
        prev = self.mode
        was_hidden = self.hidden
        self.hidden = False
        self.mode = mode
        eff_h = self._hud_content_height if mode == "hud" else 0
        self._last_geom = (mode, False, eff_h)

        if (was_hidden or prev == "mini") and mode == "mini":
            self._run_on_ui(lambda: self._apply_geometry_on_ui("mini", False, show_window=False))
            if self._island() is not None:
                self._island().set_compact(False, animate=not was_hidden)
                self._island().show()
            return

        if mode == "mini":
            self._run_on_ui(
                lambda: self._animate_container_on_ui("mini", prev, show_window=False, content_height=eff_h)
            )
            # Pre-stage hidden WebView2 back to Overlay DOM so next Overlay open has zero flash
            threading.Thread(
                target=self._eval_js,
                args=("window.__peterPoolPrepareMode?.('hud')",),
                daemon=True,
            ).start()
            return

        def _prepare_then_show() -> None:
            # Ensure React commits target viewMode & CSS class BEFORE showing native WinForms surface
            self._eval_js(f"window.__peterPoolPrepareMode?.({json.dumps(mode)})")
            time.sleep(0.03)
            self._run_on_ui(
                lambda: self._animate_container_on_ui(
                    mode,
                    "mini" if (was_hidden or prev == "mini") else prev,
                    show_window=True,
                    content_height=eff_h,
                )
            )

        threading.Thread(target=_prepare_then_show, name="hud-show-mode", daemon=True).start()

    def open_new_chat_overlay(self) -> None:
        self._island_conv_id = None
        if self._island() is not None:
            self._island().set_state(status_text="")
        self.hidden = False
        self.mode = "hud"
        eff_h = self._hud_content_height
        self._last_geom = ("hud", False, eff_h)

        def _prepare_new_chat() -> None:
            self._eval_js("window.__peterPoolNewChat?.()")
            time.sleep(0.03)
            self._run_on_ui(
                lambda: self._animate_container_on_ui(
                    "hud",
                    "mini",
                    show_window=True,
                    content_height=eff_h,
                )
            )

        threading.Thread(target=_prepare_new_chat, name="hud-new-chat", daemon=True).start()

    def hide_to_tray(self) -> None:
        self.hidden = True
        island = self._island()
        if island is not None:
            island.hide()

        def _hide() -> None:
            win = self._win()
            native = getattr(win, "native", None) if win else None
            if native is not None and not getattr(native, "IsDisposed", False):
                native.Hide()

        self._run_on_ui(_hide)

    def minimize_window(self) -> None:
        """Minimize Overlay/Console to the Windows Taskbar so it stays listed in Task Manager."""
        def _min() -> None:
            win = self._win()
            native = getattr(win, "native", None) if win else None
            if native is not None and not getattr(native, "IsDisposed", False):
                from System.Windows.Forms import FormWindowState

                native.ShowInTaskbar = True
                if not native.Visible:
                    native.Show()
                native.WindowState = FormWindowState.Minimized

        self._run_on_ui(_min)

    def toggle_from_hotkey(self) -> None:
        if self.hidden or self.mode == "mini":
            self.show_mode("hud")
        else:
            self.show_mode("mini")

    def _stop_stream(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _live_transcribe_loop(self, session_id: int) -> None:
        """Stream rolling audio snippets every ~0.85s so spoken text updates live."""
        last_req_ts = 0.0
        last_frame_count = 0
        with httpx.Client(timeout=4.5) as client:
            while self._recording and self._voice_session_id == session_id:
                time.sleep(0.22)
                if not self._recording or self._voice_session_id != session_id:
                    break
                vad = self._vad
                if vad is None or not vad.speech_started or vad.speech_seconds < 0.35:
                    continue
                now = time.monotonic()
                if now - last_req_ts < LIVE_PARTIAL_INTERVAL:
                    continue
                frames_snap = list(self._audio_frames)
                frame_count = len(frames_snap)
                if frame_count <= last_frame_count or frame_count == 0:
                    continue
                total_samples = sum(int(f.shape[0]) for f in frames_snap)
                if total_samples < int(SAMPLE_RATE * LIVE_PARTIAL_MIN_AUDIO_SEC):
                    continue

                last_req_ts = now
                last_frame_count = frame_count
                wav_bytes = _pcm_frames_to_wav_bytes(frames_snap, SAMPLE_RATE)
                try:
                    resp = client.post(
                        f"{API_BASE}/voice/transcribe",
                        params={"fast": "true"},
                        files={"audio": ("partial.wav", wav_bytes, "audio/wav")},
                    )
                    resp.raise_for_status()
                    partial = (resp.json().get("text") or "").strip()
                except Exception:
                    continue

                if not self._recording or self._voice_session_id != session_id:
                    break
                if partial:
                    self._last_partial = partial
                    island = self._island()
                    if self.mode == "mini" and island is not None:
                        island.set_state(recording=True, status_text=f"Listening: {partial}")
                    if self._win() is not None:
                        self._eval_js(f"window.__peterPoolVoicePartial?.({json.dumps(partial)})")

    def sync_run_state(self, running: bool, status_text: str = "") -> None:
        """Mirror active Overlay/Full-UI prompt progress & output onto Dynamic Island / Punch-Hole."""
        island = self._island()
        if island is None or self._recording:
            return
        if running:
            island.set_state(running=True, status_text=status_text.strip() or "Thinking...")
        elif status_text.strip():
            island.set_state(running=False, status_text=status_text.strip())
        elif island.running_task:
            island.set_state(running=False)

    def toggle_native_voice(
        self,
        seed_frames: list[np.ndarray] | None = None,
        auto_speak_reply: bool = False,
        from_wake: bool = False,
    ) -> dict[str, object]:
        speaker = self._speaker()
        if speaker is not None and speaker.is_speaking:
            speaker.stop()

        if self._recording:
            self._finish_voice()
            return {"recording": False}

        island = self._island()
        if island is not None and island.running_task:
            self._eval_js("window.__peterPoolAbortRun?.()")
            island.set_state(running=False, status_text="Stopped.")
            return {"recording": False, "stopped": True}

        waker = self._waker()
        if waker is not None:
            waker.pause_for_capture()

        now = time.monotonic()
        with self._voice_lock:
            self._voice_session_id += 1
            session_id = self._voice_session_id
            self._audio_frames = [np.asarray(f, dtype=np.int16).reshape(-1, 1).copy() for f in seed_frames] if seed_frames else []
            self._vad = VoiceActivityDetector(
                start_ts=now,
                sample_rate=SAMPLE_RATE,
                base_threshold=VAD_BASE_THRESHOLD,
                silence_seconds=VAD_SILENCE_SECONDS,
                min_speech_seconds=VAD_MIN_SPEECH_SECONDS,
                no_speech_timeout=VAD_NO_SPEECH_TIMEOUT,
            )
            if self._audio_frames:
                for idx, chunk in enumerate(self._audio_frames):
                    self._vad.process_chunk(chunk, now + 0.25 + idx * 0.08)
            self._auto_stop_dispatched = False
            self._last_partial = ""
            self._auto_speak_next = bool(auto_speak_reply or self._voice_output_pref)

            try:
                def _cb(indata, _frames, _time, _status) -> None:
                    mono_col = np.asarray(indata, dtype=np.int16).reshape(-1, 1).copy()
                    self._audio_frames.append(mono_col)
                    vad = self._vad
                    if vad is not None and not self._auto_stop_dispatched:
                        event = vad.process_chunk(mono_col, time.monotonic())
                        if event in ("stop_silence", "timeout"):
                            self._auto_stop_dispatched = True
                            threading.Thread(
                                target=self._finish_voice,
                                args=(session_id,),
                                daemon=True,
                            ).start()

                self._stream = sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    callback=_cb,
                )
                self._stream.start()
            except Exception as exc:
                self._auto_speak_next = False
                if waker is not None:
                    waker.resume_after_capture()
                return {"recording": False, "error": f"Mic unavailable: {exc}"}

            self._recording = True
            if self._island() is not None:
                self._island().set_state(
                    recording=True,
                    status_text="Listening... speak now" if (self.mode == "mini" or from_wake) else None,
                )
            if from_wake and self._win() is not None:
                self._eval_js("window.__peterPoolVoiceState?.(true)")
            self._timer = threading.Timer(MAX_RECORD_SECONDS, self._finish_voice, args=(session_id,))
            self._timer.daemon = True
            self._timer.start()
            threading.Thread(
                target=self._live_transcribe_loop,
                args=(session_id,),
                name="voice-live-partial",
                daemon=True,
            ).start()
        return {"recording": True}

    def _finish_voice(self, session_id: int | None = None) -> None:
        with self._voice_lock:
            if not self._recording:
                return
            if session_id is not None and session_id != self._voice_session_id:
                return
            self._recording = False
            self._voice_session_id += 1
            self._stop_stream()
            frames = list(self._audio_frames)
            self._audio_frames = []
            vad = self._vad
            last_partial = self._last_partial
            self._last_partial = ""
            auto_speak = self._auto_speak_next
            self._auto_speak_next = False

        waker = self._waker()
        if waker is not None and self._wake_enabled:
            waker.resume_after_capture()

        run_in_island = self.mode == "mini"
        heard_speech = bool(vad and vad.speech_started and vad.speech_seconds >= VAD_MIN_SPEECH_SECONDS)
        if self._island() is not None:
            status = None
            if run_in_island:
                if not heard_speech:
                    status = "No speech detected."
                elif last_partial:
                    status = f"Transcribing: {last_partial}..."
                else:
                    status = "Transcribing..."
            self._island().set_state(
                recording=False,
                running=bool(run_in_island and heard_speech),
                status_text=status,
            )

        wav_bytes = _pcm_frames_to_wav_bytes(frames, SAMPLE_RATE)

        if self._win() is not None:
            self._eval_js("window.__peterPoolVoiceState?.(false)")
            if heard_speech:
                self._eval_js(
                    f"window.__peterPoolVoiceProcessing?.(true, {json.dumps(last_partial or 'Transcribing...')})"
                )

        if len(wav_bytes) <= 44 or not heard_speech:
            if self._win() is not None:
                self._eval_js("window.__peterPoolVoiceProcessing?.(false)")
                if not run_in_island and not heard_speech:
                    self._eval_js("window.__peterPoolVoicePartial?.('')")
            return

        def transcribe() -> None:
            try:
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(
                        f"{API_BASE}/voice/transcribe",
                        files={"audio": ("voice.wav", wav_bytes, "audio/wav")},
                    )
                    resp.raise_for_status()
                    text = (resp.json().get("text") or "").strip()
            except Exception as exc:
                if last_partial and not run_in_island:
                    self._eval_js(
                        f"window.__peterPoolVoiceTranscript?.({json.dumps(last_partial)}, {json.dumps(auto_speak)})"
                    )
                    return
                if run_in_island and self._island() is not None:
                    self._island().set_state(running=False, status_text=f"Voice error: {exc}")
                self._eval_js("window.__peterPoolVoiceProcessing?.(false)")
                self._eval_js(
                    f"window.__peterPoolVoiceState?.(false, {json.dumps(str(exc))})"
                )
                return

            if not text:
                if run_in_island and self._island() is not None:
                    self._island().set_state(running=False, status_text="Did not catch that.")
                self._eval_js("window.__peterPoolVoiceProcessing?.(false)")
                return

            if run_in_island and self._island() is not None:
                self._island().set_state(running=True, status_text=f"Running: {text}")
                self._eval_js(f"window.__peterPoolVoiceProcessing?.(true, {json.dumps(text)})")
                try:
                    with httpx.Client(timeout=90.0) as client:
                        res = client.post(
                            f"{API_BASE}/agent/run",
                            json={
                                "message": text,
                                "conversation_id": self._island_conv_id,
                            },
                        )
                        res.raise_for_status()
                        payload = res.json()
                    cid = payload.get("conversation_id")
                    if isinstance(cid, int):
                        self._island_conv_id = cid
                        self._eval_js(f"window.__peterPoolLoadConv?.({cid})")
                    reply = (payload.get("reply") or "Done.").strip()
                except Exception as exc:
                    reply = f"Error: {exc}"
                finally:
                    self._eval_js("window.__peterPoolVoiceProcessing?.(false)")
                self._island().set_state(running=False, status_text=reply)
                if auto_speak and reply:
                    speaker = self._speaker()
                    if speaker is not None:
                        speaker.speak_async(reply, msg_id=f"island-{int(time.time() * 1000)}", voice=self._tts_voice)
                return

            self._eval_js(
                f"window.__peterPoolVoiceTranscript?.({json.dumps(text)}, {json.dumps(auto_speak)})"
            )

        threading.Thread(target=transcribe, daemon=True).start()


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
        )
        self.island = NativeDynamicIsland(
            on_new_chat=self.bridge.open_new_chat_overlay,
            on_voice=self.bridge.toggle_native_voice,
            on_overlay=lambda: self.bridge.show_mode("hud"),
            on_close=self.bridge.hide_to_tray,
            on_wake_toggle=self.bridge.toggle_wake_word,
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
