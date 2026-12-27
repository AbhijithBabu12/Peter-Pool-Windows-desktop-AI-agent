"""PyWebView <-> Python desktop bridge for Peter Pool mode sizing, audio capture, TTS & wake word."""

from __future__ import annotations

import ctypes
import io
import json
import os
from pathlib import Path
import threading
import time
import wave

import httpx
import numpy as np
import sounddevice as sd
import webview
import win32con
import win32gui

from backend.tts import DEFAULT_EDGE_VOICE, NeuralSpeaker, play_soft_wake_chime
from backend.voice import VoiceActivityDetector
from backend.wake_word import (
    WakeWordListener,
    list_input_devices,
    resample_mono_to_16k,
    select_preferred_input_device,
)
from dynamic_island_win32 import NativeDynamicIsland


API_BASE = os.getenv("PETER_POOL_API_URL", "http://127.0.0.1:8000").rstrip("/")
ICON_PATH = Path(__file__).resolve().parent / "assests" / "peter_pool.ico"

SAMPLE_RATE = 16000
MAX_RECORD_SECONDS = 15
VAD_BASE_THRESHOLD = 260.0
VAD_SILENCE_SECONDS = 0.95
VAD_MIN_SPEECH_SECONDS = 0.22
VAD_NO_SPEECH_TIMEOUT = 4.5
LIVE_PARTIAL_INTERVAL = 0.85
LIVE_PARTIAL_MIN_AUDIO_SEC = 0.45

_BRIDGE_WINDOWS: dict[int, webview.Window] = {}
_BRIDGE_ISLANDS: dict[int, NativeDynamicIsland] = {}
_BRIDGE_SPEAKERS: dict[int, NeuralSpeaker] = {}
_BRIDGE_WAKERS: dict[int, WakeWordListener] = {}

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2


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
        self._input_device: str = ""
        self._wake_launching: bool = False
        self._wake_status_timer: threading.Timer | None = None
        self._using_wake_passthrough: bool = False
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

    def list_input_devices(self) -> list[dict[str, str]]:
        return list_input_devices()

    def set_input_device(self, device_name: str) -> dict[str, object]:
        clean = (device_name or "").strip()
        changed = clean != self._input_device
        self._input_device = clean
        waker = self._waker()
        if waker is not None:
            waker.input_device_name = clean
            if changed and self._wake_enabled and not self._recording:
                def _restart_waker() -> None:
                    waker.stop()
                    waker.start()

                threading.Thread(target=_restart_waker, name="wake-mic-switch", daemon=True).start()
        return {"input_device": self._input_device}

    def get_voice_prefs(self) -> dict[str, object]:
        waker = self._waker()
        return {
            "wake_enabled": bool(self._wake_enabled),
            "tts_voice": self._tts_voice,
            "input_device": self._input_device,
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
        if waker is not None and not waker.is_streaming_active():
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
        target_h = max(180, min(680, int(target_h)))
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
        clamped = max(180, min(680, int(height)))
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
            self._hud_content_height = max(180, min(680, int(content_height)))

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
            threading.Thread(
                target=self._eval_js,
                args=("window.__peterPoolPrepareMode?.('hud')",),
                daemon=True,
            ).start()
            return

        def _prepare_then_show() -> None:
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
            self._using_wake_passthrough = False

            def _push_16k_frame(mono16: np.ndarray) -> None:
                mono_col = np.asarray(mono16, dtype=np.int16).reshape(-1, 1).copy()
                if mono_col.size == 0:
                    return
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

            if waker is not None and waker.start_passthrough(_push_16k_frame):
                self._using_wake_passthrough = True
            else:
                if waker is not None:
                    waker.pause_for_capture()
                try:
                    dev_idx, dev_rate = select_preferred_input_device(self._input_device)

                    def _cb(indata, _frames, _time, _status) -> None:
                        mono_raw = (indata[:, 0] if indata.ndim > 1 else indata).copy()
                        _push_16k_frame(resample_mono_to_16k(mono_raw, dev_rate))

                    stream_kwargs: dict[str, object] = {
                        "samplerate": dev_rate,
                        "channels": 1,
                        "dtype": "int16",
                        "blocksize": 0,
                        "callback": _cb,
                    }
                    if dev_idx is not None:
                        stream_kwargs["device"] = dev_idx
                    self._stream = sd.InputStream(**stream_kwargs)
                    self._stream.start()
                except Exception as exc:
                    self._auto_speak_next = False
                    if waker is not None and self._wake_enabled:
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
            used_passthrough = self._using_wake_passthrough
            self._using_wake_passthrough = False
            self._stop_stream()
            frames = list(self._audio_frames)
            self._audio_frames = []
            vad = self._vad
            last_partial = self._last_partial
            self._last_partial = ""
            auto_speak = self._auto_speak_next
            self._auto_speak_next = False

        waker = self._waker()
        if waker is not None:
            if used_passthrough:
                waker.stop_passthrough()
            elif self._wake_enabled:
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

    def handle_dropped_image(self, file_path: str, prompt: str = "") -> None:
        """Analyze an image or code/document file dropped onto the Dynamic Island / Punch Hole."""
        drop_path = Path(file_path)
        if not drop_path.is_file():
            return
        is_image = drop_path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".jfif"}
        island = self._island()
        if island is not None:
            island.set_state(running=True, status_text=f"Reading {drop_path.name}...")
        self._eval_js(f"window.__peterPoolVoiceProcessing?.(true, {json.dumps(f'Reading {drop_path.name}')})")

        def _worker() -> None:
            try:
                raw_bytes = drop_path.read_bytes()
                data = {"prompt": prompt}
                if is_image:
                    data["mode"] = "auto"
                if self._island_conv_id is not None:
                    data["conversation_id"] = str(self._island_conv_id)
                endpoint = f"{API_BASE}/vision/analyze" if is_image else f"{API_BASE}/files/analyze"
                field_name = "image" if is_image else "file"
                with httpx.Client(timeout=45.0) as client:
                    resp = client.post(
                        endpoint,
                        data=data,
                        files={field_name: (drop_path.name, raw_bytes, "application/octet-stream")},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                cid = payload.get("conversation_id")
                if isinstance(cid, int):
                    self._island_conv_id = cid
                reply = (payload.get("reply") or "Done.").strip()
                self._eval_js(
                    f"window.__peterPoolImageAnalyzed?.({json.dumps({**payload, 'prompt': prompt})})"
                )
                if island is not None:
                    island.set_state(running=False, status_text=reply)
                if self._voice_output_pref and reply:
                    speaker = self._speaker()
                    if speaker is not None:
                        speaker.speak_async(reply, msg_id=f"ocr-{int(time.time() * 1000)}", voice=self._tts_voice)
            except Exception as exc:
                err_txt = f"Image OCR error: {exc}"
                if island is not None:
                    island.set_state(running=False, status_text=err_txt)
                self._eval_js(f"window.__peterPoolVoiceState?.(false, {json.dumps(err_txt)})")
            finally:
                self._eval_js("window.__peterPoolVoiceProcessing?.(false)")

        threading.Thread(target=_worker, name="island-image-ocr", daemon=True).start()
