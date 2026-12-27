from __future__ import annotations

import os
import time
from typing import Any
from urllib.parse import quote

import win32gui

from backend.tools import applications, desktop, keyboard
from backend.tools.uia_helpers import fuzzy_text_score, uia_session, win32_click


def _find_spotify_hwnd() -> int | None:
    matches: list[int] = []

    def _cb(hwnd: int, _extra: Any) -> bool:
        if win32gui.IsWindowVisible(hwnd):
            if keyboard._hwnd_matches_process(hwnd, "Spotify.exe"):
                matches.append(hwnd)
        return True

    win32gui.EnumWindows(_cb, None)
    return matches[0] if matches else None


def _is_spotify_playing(hwnd: int, previous_title: str = "") -> bool:
    """Confirm Spotify Desktop actually entered playing state via transport Pause button or window title."""
    try:
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if title and title != previous_title and title.lower() not in ("spotify", "spotify premium", "spotify free"):
            return True
    except Exception:
        pass

    try:
        with uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = uia.CreatePropertyCondition(
                uia_mod.UIA_ControlTypePropertyId,
                uia_mod.UIA_ButtonControlTypeId,
            )
            buttons = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            win_rect = win32gui.GetWindowRect(hwnd)
            win_bottom = win_rect[3]
            for i in range(buttons.Length):
                btn = buttons.GetElement(i)
                low = (btn.CurrentName or "").strip().lower()
                if low != "pause":
                    continue
                try:
                    rect = btn.CurrentBoundingRectangle
                    if rect.bottom >= win_bottom - 115:
                        return True
                except Exception:
                    return True
    except Exception:
        pass
    return False


def _click_spotify_play_button(hwnd: int, query: str) -> bool:
    """Use Windows UIAutomation (with CoInitialize) to click the best matching Play button in Spotify."""
    try:
        prev_title = (win32gui.GetWindowText(hwnd) or "").strip()
    except Exception:
        prev_title = ""

    target_btn = None
    target_rect = None

    try:
        with uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = uia.CreatePropertyCondition(
                uia_mod.UIA_ControlTypePropertyId,
                uia_mod.UIA_ButtonControlTypeId,
            )
            buttons = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            win_rect = win32gui.GetWindowRect(hwnd)
            win_left, win_top, win_right, win_bottom = win_rect

            generic_top_play = None
            generic_rect = None
            named_candidates: list[tuple[float, Any, Any]] = []

            for i in range(buttons.Length):
                btn = buttons.GetElement(i)
                name = (btn.CurrentName or "").strip()
                if not name:
                    continue
                low = name.lower()
                if low in ("pause", "play/pause"):
                    continue

                try:
                    rect = btn.CurrentBoundingRectangle
                    # Transport bar sits at bottom ~110px; skip it completely
                    if rect.bottom > win_bottom - 110:
                        continue
                    # Ignore items scrolled above the viewport or completely outside window
                    if rect.bottom <= win_top + 48 or rect.top >= win_bottom - 110:
                        continue
                except Exception:
                    rect = None

                if low == "play":
                    if generic_top_play is None:
                        generic_top_play = btn
                        generic_rect = rect
                elif low.startswith("play "):
                    track_title = name[5:].strip()
                    score = fuzzy_text_score(query, track_title) if query else 0.5
                    named_candidates.append((score, btn, rect))

            if named_candidates:
                named_candidates.sort(key=lambda item: item[0], reverse=True)
                best_score, best_named, best_rect = named_candidates[0]
                if best_score >= 0.62 or generic_top_play is None:
                    target_btn = best_named
                    target_rect = best_rect
                else:
                    target_btn = generic_top_play
                    target_rect = generic_rect
            elif generic_top_play is not None:
                target_btn = generic_top_play
                target_rect = generic_rect

            if target_btn is not None:
                try:
                    pattern = target_btn.GetCurrentPattern(uia_mod.UIA_InvokePatternId)
                    invoke = pattern.QueryInterface(uia_mod.IUIAutomationInvokePattern)
                    invoke.Invoke()
                    time.sleep(0.45)
                    if _is_spotify_playing(hwnd, prev_title):
                        return True
                except Exception:
                    pass

            # Physical click fallback when Electron/Chromium ignores background Invoke()
            if target_rect is not None:
                try:
                    cx = int((target_rect.left + target_rect.right) // 2)
                    cy = int((target_rect.top + target_rect.bottom) // 2)
                    if win_left < cx < win_right and win_top + 48 < cy < win_bottom - 110:
                        keyboard.focus_window("Spotify", wait_seconds=1.0, process_name="Spotify.exe")
                        win32_click(cx, cy)
                        time.sleep(0.45)
                        if _is_spotify_playing(hwnd, prev_title):
                            return True
                except Exception:
                    pass
    except Exception:
        return False

    return False


def _search_in_spotify_ui(hwnd: int, query: str) -> bool:
    """Focus Spotify's built-in Search bar and submit query cleanly when spotify:search URI hangs."""
    try:
        keyboard.focus_window("Spotify", wait_seconds=1.5, process_name="Spotify.exe")
        with uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = uia.CreatePropertyCondition(
                uia_mod.UIA_ControlTypePropertyId,
                uia_mod.UIA_ButtonControlTypeId,
            )
            btns = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            search_btn_rect = None
            for i in range(btns.Length):
                b = btns.GetElement(i)
                name = (b.CurrentName or "").strip()
                if name in ("Clear search field", "Search"):
                    try:
                        b.GetCurrentPattern(uia_mod.UIA_InvokePatternId).QueryInterface(
                            uia_mod.IUIAutomationInvokePattern
                        ).Invoke()
                        time.sleep(0.2)
                    except Exception:
                        pass
                if name == "Search" and search_btn_rect is None:
                    try:
                        search_btn_rect = b.CurrentBoundingRectangle
                    except Exception:
                        pass

            if search_btn_rect is not None:
                win32_click(search_btn_rect.right + 70, (search_btn_rect.top + search_btn_rect.bottom) // 2)
                time.sleep(0.18)

        keyboard.press_hotkey("ctrl+a")
        keyboard.type_text(query)
        time.sleep(0.15)
        keyboard.press_hotkey("enter")
        return True
    except Exception:
        return False


def play_spotify(query: str = "") -> dict[str, Any]:
    """Open Spotify Desktop, search a song/artist cleanly (%20, not +), and confirm playback."""
    clean_query = query.replace("+", " ").strip()
    if not clean_query:
        applications.open_application("spotify")
        keyboard.focus_window("Spotify", wait_seconds=2.5, process_name="Spotify.exe")
        time.sleep(0.3)
        desktop.media_control("play_pause", target_app="spotify")
        return {"application": "Spotify", "action": "play_pause", "auto_play": True}

    if not _find_spotify_hwnd():
        applications.open_application("spotify")
        for _ in range(12):
            if _find_spotify_hwnd():
                break
            time.sleep(0.45)

    uri = f"spotify:search:{quote(clean_query)}"
    os.startfile(uri)
    time.sleep(1.8)
    focused = keyboard.focus_window("Spotify", wait_seconds=3.0, process_name="Spotify.exe")
    hwnd = _find_spotify_hwnd()
    played = False
    used_ui_fallback = False
    if hwnd:
        for attempt in range(6):
            if _click_spotify_play_button(hwnd, clean_query):
                played = True
                break
            # spotify:search: URI can spin on 'Loading' in Windows Spotify; type directly into Search bar
            if attempt == 1 and not used_ui_fallback:
                used_ui_fallback = True
                _search_in_spotify_ui(hwnd, clean_query)
                time.sleep(1.8)
            else:
                time.sleep(0.55)

    if not played:
        raise RuntimeError(
            f"Opened Spotify search for '{clean_query}', but could not confirm playback started."
        )

    return {
        "application": "Spotify",
        "query": clean_query,
        "uri": uri,
        "window_focused": focused,
        "auto_play": True,
    }
