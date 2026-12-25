from __future__ import annotations

import ctypes
import os
import re
import time
from contextlib import contextmanager
from difflib import SequenceMatcher
from typing import Any, Iterator
from urllib.parse import quote

import win32gui

from backend.tools import applications, desktop, keyboard


def _win32_click(x: int, y: int) -> None:
    """Left-click at screen coordinates via user32.dll (zero external dependencies)."""
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    time.sleep(0.03)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP


def _win32_right_click(x: int, y: int) -> None:
    """Right-click at screen coordinates via user32.dll to open message context menus."""
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    user32.mouse_event(0x0008, 0, 0, 0, 0)  # MOUSEEVENTF_RIGHTDOWN
    time.sleep(0.03)
    user32.mouse_event(0x0010, 0, 0, 0, 0)  # MOUSEEVENTF_RIGHTUP


@contextmanager
def _uia_session() -> Iterator[tuple[Any, Any]]:
    """Initialize COM on the calling thread and yield (uia_mod, uia_root_factory)."""
    import comtypes
    import comtypes.client

    initialized = False
    try:
        comtypes.CoInitialize()
        initialized = True
    except OSError:
        # Thread may already have COM initialized (e.g. different apartment mode)
        initialized = False

    try:
        uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}",
            interface=uia_mod.IUIAutomation,
        )
        yield uia_mod, uia
    finally:
        if initialized:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


def _phonetic_skeleton(text: str) -> str:
    """Collapse vowels and double consonants so phonetic typos match real titles."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    cleaned = re.sub(r"(.)\1+", r"\1", cleaned)
    cleaned = re.sub(r"[aeiouyh]+", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _fuzzy_text_score(query: str, candidate: str) -> float:
    """Combine normalized ratio, token overlap, and phonetic skeleton similarity."""
    q = re.sub(r"[^a-z0-9\s]", " ", query.lower()).strip()
    c = re.sub(r"[^a-z0-9\s]", " ", candidate.lower()).strip()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if q in c:
        return 0.92

    q_tokens = [t for t in q.split() if t]
    c_tokens = [t for t in c.split() if t]
    token_hits = sum(
        1
        for qt in q_tokens
        if any(
            qt == ct or qt in ct or SequenceMatcher(None, qt, ct).ratio() >= 0.72
            for ct in c_tokens
        )
    )
    token_score = token_hits / max(len(q_tokens), 1)
    seq_score = SequenceMatcher(None, q, c).ratio()
    skel_score = SequenceMatcher(None, _phonetic_skeleton(q), _phonetic_skeleton(c)).ratio()
    return max(token_score * 0.65 + seq_score * 0.35, token_score * 0.55 + skel_score * 0.45)


def _contact_name_matches(query: str, candidate: str) -> bool:
    """Require strict enough token verification so missing WhatsApp contacts fail loudly."""
    q = re.sub(r"[^a-z0-9\s]", " ", query.lower()).strip()
    c = re.sub(r"[^a-z0-9\s]", " ", candidate.lower()).strip()
    if not q or not c:
        return False
    if q == c or q in c:
        return True

    q_tokens = [t for t in q.split() if len(t) >= 2] or [q]
    c_tokens = [t for t in c.split() if t]
    if not c_tokens:
        return False

    matched_tokens = 0
    for qt in q_tokens:
        if any(qt == ct or ct.startswith(qt) or SequenceMatcher(None, qt, ct).ratio() >= 0.84 for ct in c_tokens):
            matched_tokens += 1

    # Single-word contact: token must clearly match; multi-word: every word must match
    return matched_tokens == len(q_tokens)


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
        with _uia_session() as (uia_mod, uia):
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
        with _uia_session() as (uia_mod, uia):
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
                    score = _fuzzy_text_score(query, track_title) if query else 0.5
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
                        _win32_click(cx, cy)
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
        with _uia_session() as (uia_mod, uia):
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
                _win32_click(search_btn_rect.right + 70, (search_btn_rect.top + search_btn_rect.bottom) // 2)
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


def _find_whatsapp_hwnd() -> int | None:
    matches: list[int] = []

    def _cb(hwnd: int, _extra: Any) -> bool:
        if win32gui.IsWindowVisible(hwnd):
            title = (win32gui.GetWindowText(hwnd) or "").lower()
            if (
                keyboard._hwnd_matches_process(hwnd, "WhatsApp.exe")
                or keyboard._hwnd_matches_process(hwnd, "WhatsApp.Root.exe")
                or title == "whatsapp"
            ):
                matches.append(hwnd)
        return True

    win32gui.EnumWindows(_cb, None)
    return matches[0] if matches else None


def _extract_whatsapp_title(row_name: str) -> str:
    """Strip trailing timestamp, date, and preview text from a WhatsApp row label."""
    cleaned = re.sub(r"^view\s+status\s+", "", row_name.strip(), flags=re.IGNORECASE)
    stripped = re.split(
        r"\s+(?:"
        r"\d{1,2}:\d{2}(?:\s*(?:am|pm))?"
        r"|yesterday|today"
        r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
        r"|last\s+(?:week|month|year)"
        r"|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
        r"|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
        r")\b",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return stripped.strip() or cleaned


def _uia_whatsapp_sidebar_condition(uia_mod: Any, uia: Any) -> Any:
    """Filter UIA query to row items and section headers so WebView2 never serializes 18k raw panes."""
    types = [
        uia_mod.UIA_DataItemControlTypeId,
        uia_mod.UIA_ListItemControlTypeId,
        uia_mod.UIA_TextControlTypeId,
        uia_mod.UIA_ButtonControlTypeId,
    ]
    cond = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, types[0])
    for ct in types[1:]:
        nxt = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, ct)
        cond = uia.CreateOrCondition(cond, nxt)
    return cond


def _try_send_in_active_chat(hwnd: int, contact: str, message: str, send: bool) -> str | None:
    """Fast-path continuous messaging when WhatsApp's active chat ('Type a message to <X>') already matches contact."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return None
    try:
        win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
        sidebar_max_x = win_left + int((win_right - win_left) * 0.42)
        with _uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = uia.CreatePropertyCondition(
                uia_mod.UIA_ControlTypePropertyId,
                uia_mod.UIA_EditControlTypeId,
            )
            edits = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            count = min(int(edits.Length), 40)
            for i in range(count):
                try:
                    el = edits.GetElement(i)
                    raw_name = (el.CurrentName or "").strip()
                    low = raw_name.lower()
                    rect = el.CurrentBoundingRectangle
                except Exception:
                    continue
                if not low.startswith("type a message to "):
                    continue
                if rect.left < sidebar_max_x or rect.right > win_right or rect.top < win_top or rect.bottom > win_bottom:
                    continue
                target_name = raw_name[len("type a message to ") :].strip()
                if "," in target_name and "," not in contact:
                    continue
                if not _contact_name_matches(contact, target_name):
                    continue
                cx = int((rect.left + rect.right) // 2)
                cy = int((rect.top + rect.bottom) // 2)
                _win32_click(cx, cy)
                time.sleep(0.12)
                keyboard.type_text(message)
                if send:
                    time.sleep(0.15)
                    keyboard.press_hotkey("enter")
                    time.sleep(0.18)
                return target_name
    except Exception:
        pass
    return None


def _focus_whatsapp_search_box(hwnd: int) -> None:
    """Focus WhatsApp's global chat search box reliably, even when a chat is already open."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        keyboard.press_hotkey("ctrl+f")
        return

    try:
        win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
        sidebar_max_x = win_left + int((win_right - win_left) * 0.45)
        with _uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = uia.CreatePropertyCondition(
                uia_mod.UIA_ControlTypePropertyId,
                uia_mod.UIA_EditControlTypeId,
            )
            edits = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            count = min(int(edits.Length), 40)
            for i in range(count):
                try:
                    el = edits.GetElement(i)
                    name = (el.CurrentName or "").strip().lower()
                    rect = el.CurrentBoundingRectangle
                except Exception:
                    continue
                if (
                    rect.left >= win_left + 40
                    and rect.right <= sidebar_max_x
                    and rect.top >= win_top + 40
                    and rect.bottom <= win_bottom
                ):
                    if "search" in name or "new chat" in name:
                        cx = int(rect.left + min(120, max(24, (rect.right - rect.left) // 3)))
                        cy = int((rect.top + rect.bottom) // 2)
                        _win32_click(cx, cy)
                        time.sleep(0.12)
                        return
    except Exception:
        pass

    keyboard.press_hotkey("ctrl+f")


def _focus_whatsapp_compose_box(hwnd: int) -> None:
    """Click the active chat's 'Type a message' input box before typing so messages never hit Search."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return

    keyboard.focus_window("WhatsApp", wait_seconds=0.8, process_name="WhatsApp.exe")
    try:
        win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
        sidebar_max_x = win_left + int((win_right - win_left) * 0.42)
        with _uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = uia.CreatePropertyCondition(
                uia_mod.UIA_ControlTypePropertyId,
                uia_mod.UIA_EditControlTypeId,
            )
            edits = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            count = min(int(edits.Length), 40)
            for i in range(count):
                try:
                    el = edits.GetElement(i)
                    name = (el.CurrentName or "").strip().lower()
                    rect = el.CurrentBoundingRectangle
                except Exception:
                    continue
                if "search" in name or "meta ai" in name:
                    continue
                if (
                    rect.left >= sidebar_max_x
                    and rect.right <= win_right
                    and rect.top >= win_top + int((win_bottom - win_top) * 0.55)
                    and rect.bottom <= win_bottom
                ):
                    cx = int((rect.left + rect.right) // 2)
                    cy = int((rect.top + rect.bottom) // 2)
                    _win32_click(cx, cy)
                    time.sleep(0.15)
                    return
    except Exception:
        pass


def _select_best_whatsapp_candidate(
    contact: str,
    rows: list[tuple[str, tuple[int, int, int, int]]],
    contacts_top: int | None = None,
    messages_top: int | None = None,
) -> tuple[str, tuple[int, int, int, int]] | None:
    """Rank sidebar chat/contact rows, rejecting Messages hits and comma/sender group false matches."""
    q = re.sub(r"[^a-z0-9\s]", " ", contact.lower()).strip()
    if not q:
        return None

    scored: list[tuple[tuple[int, int, int], str, tuple[int, int, int, int]]] = []
    for raw_name, rect_tuple in rows:
        _left, top, _right, _bottom = rect_tuple
        if messages_top is not None and top >= messages_top:
            continue

        title_part = _extract_whatsapp_title(raw_name)
        # Multi-person unnamed WhatsApp groups render as comma-separated participant names
        if "," in title_part and "," not in contact:
            continue
        if not _contact_name_matches(contact, title_part):
            continue

        clean_title = re.sub(r"[^a-z0-9\s]", " ", title_part.lower()).strip()
        if clean_title == q:
            score = 120
        elif clean_title.startswith(q + " "):
            score = 95
        else:
            score = 75

        in_contacts = contacts_top is not None and top >= contacts_top and (messages_top is None or top < messages_top)
        if in_contacts:
            score += 40

        looks_like_group = bool(
            "~" in raw_name
            or re.search(r"\S\s*:\s*(?:\S|\xa0)", raw_name[len(title_part) :])
            or "group" in clean_title.split()
        )
        if looks_like_group and not in_contacts and "group" not in q.split():
            score -= 55

        if score <= 0:
            continue
        scored.append(((score, -len(clean_title), -top), title_part, rect_tuple))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    _, best_title, best_rect = scored[0]
    return (best_title, best_rect)


def _probe_whatsapp_sidebar(hwnd: int, contact: str) -> tuple[bool, bool, tuple[str, tuple[int, int, int, int]] | None, int]:
    """Single safe UIA pass over WhatsApp's sidebar search results (COMError-resilient)."""
    ignored_labels = {
        "chats",
        "all",
        "unread",
        "favourites",
        "favorites",
        "groups",
        "new list",
        "chat filters",
        "contacts",
        "other contacts",
        "messages",
        "channels",
        "search or start a new chat",
        "search",
        "type a message",
        "new chat",
        "whatsapp",
        "meta ai",
        "ask meta ai or search",
        "view status",
        "pinned chat",
        "muted chat",
    }
    no_result_markers = (
        "no chats, contacts or messages",
        "no results found",
        "nothing found",
        "not found",
    )

    with _uia_session() as (uia_mod, uia):
        root = uia.ElementFromHandle(hwnd)
        win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
        sidebar_min_x = win_left + 42
        sidebar_max_x = win_left + int((win_right - win_left) * 0.45)

        cond = _uia_whatsapp_sidebar_condition(uia_mod, uia)
        els = root.FindAll(uia_mod.TreeScope_Descendants, cond)

        row_types = {uia_mod.UIA_DataItemControlTypeId, uia_mod.UIA_ListItemControlTypeId}
        candidates: list[tuple[str, tuple[int, int, int, int]]] = []
        contacts_top: int | None = None
        messages_top: int | None = None
        inspected_text = 0
        still_searching = False

        total = min(int(els.Length), 350)
        for i in range(total):
            try:
                el = els.GetElement(i)
                name = (el.CurrentName or "").strip()
                if not name:
                    continue
                low = name.lower()
                if any(marker in low for marker in no_result_markers):
                    return (True, False, None, max(inspected_text, 1))
                if "searching" in low:
                    still_searching = True
                    continue
                ct = el.CurrentControlType
                rect = el.CurrentBoundingRectangle
            except Exception:
                continue

            if rect.right <= sidebar_min_x or rect.left >= sidebar_max_x:
                continue
            if rect.top < win_top + 90 or rect.bottom > win_bottom:
                continue

            inspected_text += 1
            if low in ("contacts", "other contacts"):
                contacts_top = rect.top if contacts_top is None else min(contacts_top, rect.top)
                continue
            if low == "messages":
                messages_top = rect.top if messages_top is None else min(messages_top, rect.top)
                continue
            if low in ignored_labels:
                continue
            if ct not in row_types:
                continue
            if (rect.right - rect.left) < 200 or (rect.bottom - rect.top) < 36:
                continue
            candidates.append((name, (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))))

        best_match = _select_best_whatsapp_candidate(
            contact,
            candidates,
            contacts_top=contacts_top,
            messages_top=messages_top,
        )
        return (False, still_searching, best_match, inspected_text)


def _verify_and_select_whatsapp_contact(hwnd: int, contact: str) -> str:
    """Inspect WhatsApp UIA search results with COM retries; click matching contact or raise ValueError."""
    saw_ui = False
    last_error: Exception | None = None

    for attempt in range(6):
        try:
            no_results, still_searching, best_match, inspected = _probe_whatsapp_sidebar(hwnd, contact)
            if inspected > 0 or no_results:
                saw_ui = True
            if no_results:
                raise ValueError(f"Contact '{contact}' was not found in WhatsApp. No message was sent.")
            if best_match is not None:
                matched_name, (left, top, right, bottom) = best_match
                keyboard.focus_window("WhatsApp", wait_seconds=1.0, process_name="WhatsApp.exe")
                # Click on the left third of the contact row so we hit the contact row away from center overlays
                cx = int(left + min(110, max(24, (right - left) // 3)))
                cy = int((top + bottom) // 2)
                _win32_click(cx, cy)
                return matched_name
            if not still_searching and saw_ui and attempt >= 2:
                raise ValueError(f"Contact '{contact}' was not found in WhatsApp. No message was sent.")
        except ValueError:
            raise
        except Exception as exc:
            last_error = exc
        time.sleep(0.45)

    if saw_ui:
        raise ValueError(f"Contact '{contact}' was not found in WhatsApp. No message was sent.")
    if last_error is not None:
        raise RuntimeError(
            f"Could not inspect WhatsApp search results via UI Automation ({last_error}); no message was sent."
        ) from last_error
    raise RuntimeError(
        "Could not verify WhatsApp search results via UI Automation; no message was sent for safety."
    )


def send_whatsapp_message(
    contact: str,
    message: str,
    send: bool = True,
) -> dict[str, Any]:
    """Search for a contact in WhatsApp Desktop, verify the contact exists, then type/send."""
    clean_contact = contact.strip()
    clean_message = message.strip()
    if not clean_contact or not clean_message:
        raise ValueError("Both 'contact' and 'message' are required for WhatsApp.")

    focused = keyboard.focus_window("WhatsApp", wait_seconds=0.8, process_name="WhatsApp.exe")
    if not focused:
        applications.open_application("whatsapp")
        focused = keyboard.focus_window("WhatsApp", wait_seconds=4.5, process_name="WhatsApp.exe")
        if not focused:
            raise RuntimeError("Could not focus WhatsApp Desktop window after launching.")
        time.sleep(1.2)

    hwnd = _find_whatsapp_hwnd()
    if not hwnd:
        raise RuntimeError("WhatsApp Desktop window handle could not be located.")

    # Fast-path continuous messages if the target contact's chat ('Type a message to <X>') is already open
    active_match = _try_send_in_active_chat(hwnd, clean_contact, clean_message, bool(send))
    if active_match is not None:
        return {
            "application": "WhatsApp",
            "contact": active_match,
            "message": clean_message,
            "sent": bool(send),
        }

    _focus_whatsapp_search_box(hwnd)
    time.sleep(0.25)
    keyboard.press_hotkey("ctrl+a")
    keyboard.type_text(clean_contact)
    time.sleep(0.95)

    try:
        matched_contact = _verify_and_select_whatsapp_contact(hwnd, clean_contact)
    except Exception:
        try:
            keyboard.press_hotkey("esc")
        except Exception:
            pass
        raise

    time.sleep(0.5)
    _focus_whatsapp_compose_box(hwnd)
    keyboard.type_text(clean_message)
    if send:
        time.sleep(0.2)
        keyboard.press_hotkey("enter")
        time.sleep(0.2)

    return {
        "application": "WhatsApp",
        "contact": matched_contact,
        "message": clean_message,
        "sent": bool(send),
    }


def _collect_whatsapp_windows(main_hwnd: int) -> list[int]:
    """Return WhatsApp main HWND plus any visible popup/menu HWNDs owned by WhatsApp."""
    hwnds: list[int] = [main_hwnd]

    def _cb(hwnd: int, _extra: Any) -> bool:
        if hwnd != main_hwnd and win32gui.IsWindowVisible(hwnd):
            if (
                keyboard._hwnd_matches_process(hwnd, "WhatsApp.exe")
                or keyboard._hwnd_matches_process(hwnd, "WhatsApp.Root.exe")
            ):
                hwnds.append(hwnd)
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass
    return hwnds


def _ensure_whatsapp_chat_open(contact: str = "") -> int:
    """Focus WhatsApp Desktop and optionally switch to the named contact chat."""
    focused = keyboard.focus_window("WhatsApp", wait_seconds=1.5, process_name="WhatsApp.exe")
    if not focused:
        raise RuntimeError("WhatsApp Desktop is not open or could not be focused.")
    hwnd = _find_whatsapp_hwnd()
    if not hwnd:
        raise RuntimeError("WhatsApp Desktop window handle could not be located.")

    clean_contact = contact.strip()
    if clean_contact and _try_send_in_active_chat_check_only(hwnd, clean_contact) is None:
        _focus_whatsapp_search_box(hwnd)
        time.sleep(0.2)
        keyboard.press_hotkey("ctrl+a")
        keyboard.type_text(clean_contact)
        time.sleep(0.95)
        try:
            _verify_and_select_whatsapp_contact(hwnd, clean_contact)
        except Exception:
            try:
                keyboard.press_hotkey("esc")
            except Exception:
                pass
            raise
        time.sleep(0.45)
    return hwnd


def _try_send_in_active_chat_check_only(hwnd: int, contact: str) -> str | None:
    """Return active chat name if 'Type a message to <Contact>' matches contact, else None."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return None
    try:
        with _uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = uia.CreatePropertyCondition(
                uia_mod.UIA_ControlTypePropertyId,
                uia_mod.UIA_EditControlTypeId,
            )
            edits = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            for i in range(min(int(edits.Length), 40)):
                try:
                    raw_name = (edits.GetElement(i).CurrentName or "").strip()
                except Exception:
                    continue
                if raw_name.lower().startswith("type a message to "):
                    target_name = raw_name[len("type a message to ") :].strip()
                    if "," in target_name and "," not in contact:
                        continue
                    if _contact_name_matches(contact, target_name):
                        return target_name
    except Exception:
        pass
    return None


def _find_whatsapp_message_bubble(
    hwnd: int,
    message_text: str = "",
    outgoing_only: bool = True,
) -> tuple[str, tuple[int, int, int, int]]:
    """Locate a message bubble in the open WhatsApp chat pane via UIA."""
    ignored_chat_chrome = {
        "today",
        "yesterday",
        "unread messages",
        "messages and calls are end-to-end encrypted",
    }
    clean_query = message_text.strip().lower()
    win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
    sidebar_max_x = win_left + int((win_right - win_left) * 0.42)
    pane_mid_x = (sidebar_max_x + win_right) / 2.0

    matches: list[tuple[tuple[float, int], str, tuple[int, int, int, int]]] = []
    with _uia_session() as (uia_mod, uia):
        root = uia.ElementFromHandle(hwnd)
        types = [
            uia_mod.UIA_DataItemControlTypeId,
            uia_mod.UIA_ListItemControlTypeId,
            uia_mod.UIA_GroupControlTypeId,
            uia_mod.UIA_TextControlTypeId,
        ]
        cond = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, types[0])
        for ct in types[1:]:
            cond = uia.CreateOrCondition(cond, uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, ct))

        els = root.FindAll(uia_mod.TreeScope_Descendants, cond)
        for i in range(min(int(els.Length), 600)):
            try:
                el = els.GetElement(i)
                name = (el.CurrentName or "").strip()
                if not name:
                    continue
                low = name.lower()
                if low in ignored_chat_chrome or low.startswith("type a message"):
                    continue
                r = el.CurrentBoundingRectangle
            except Exception:
                continue

            if r.left < sidebar_max_x or r.right > win_right:
                continue
            if r.top < win_top + 78 or r.bottom > win_bottom - 70:
                continue
            if (r.right - r.left) < 36 or (r.bottom - r.top) < 24:
                continue

            cx = (r.left + r.right) / 2.0
            is_outgoing = (
                cx > pane_mid_x
                or r.right >= win_right - 135
                or low.startswith("you ")
                or any(tag in low for tag in ("delivered", "read", "sent"))
            )
            if outgoing_only and not is_outgoing:
                continue

            if clean_query:
                if clean_query in low:
                    score = 1.0
                else:
                    score = _fuzzy_text_score(clean_query, low)
                    if score < 0.58:
                        continue
            else:
                score = 1.0

            matches.append(((score, int(r.bottom)), name, (int(r.left), int(r.top), int(r.right), int(r.bottom))))

    if not matches:
        kind = "outgoing WhatsApp message" if outgoing_only else "WhatsApp message"
        detail = f" matching '{message_text}'" if clean_query else ""
        raise ValueError(f"Could not find an {kind}{detail} in the current chat.")

    matches.sort(key=lambda item: item[0], reverse=True)
    _, matched_name, matched_rect = matches[0]
    return matched_name, matched_rect


def _click_whatsapp_menu_item(hwnd: int, labels: tuple[str, ...]) -> str | None:
    """Find and click a WhatsApp context menu or modal confirmation button by label."""
    wanted = [lbl.lower() for lbl in labels]
    candidates_hw = _collect_whatsapp_windows(hwnd)
    for target_hw in reversed(candidates_hw):
        try:
            with _uia_session() as (uia_mod, uia):
                root = uia.ElementFromHandle(target_hw)
                types = [
                    uia_mod.UIA_MenuItemControlTypeId,
                    uia_mod.UIA_ButtonControlTypeId,
                    uia_mod.UIA_ListItemControlTypeId,
                    uia_mod.UIA_TextControlTypeId,
                ]
                cond = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, types[0])
                for ct in types[1:]:
                    cond = uia.CreateOrCondition(cond, uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, ct))
                els = root.FindAll(uia_mod.TreeScope_Descendants, cond)
                for lbl in wanted:
                    for i in range(min(int(els.Length), 120)):
                        try:
                            el = els.GetElement(i)
                            name = (el.CurrentName or "").strip()
                            if not name:
                                continue
                            low = name.lower()
                            if low == lbl or low.startswith(lbl):
                                r = el.CurrentBoundingRectangle
                                if (r.right - r.left) > 8 and (r.bottom - r.top) > 8 and r.left >= 0 and r.top >= 0:
                                    _win32_click(int((r.left + r.right) // 2), int((r.top + r.bottom) // 2))
                                    return name
                        except Exception:
                            continue
        except Exception:
            continue
    return None


def select_whatsapp_message(message_text: str = "", contact: str = "") -> dict[str, Any]:
    """Select a message bubble in the open (or named) WhatsApp chat via right-click -> Select."""
    hwnd = _ensure_whatsapp_chat_open(contact)
    label, (left, top, right, bottom) = _find_whatsapp_message_bubble(
        hwnd,
        message_text=message_text,
        outgoing_only=False,
    )
    cx = int(left + max(16, (right - left) // 3))
    cy = int((top + bottom) // 2)
    _win32_right_click(cx, cy)
    time.sleep(0.28)
    clicked = _click_whatsapp_menu_item(hwnd, ("select messages", "select"))
    if not clicked:
        try:
            keyboard.press_hotkey("esc")
        except Exception:
            pass
        _win32_click(cx, cy)
        return {"application": "WhatsApp", "selected": True, "mode": "focus_click", "message": label[:160]}
    return {"application": "WhatsApp", "selected": True, "mode": clicked, "message": label[:160]}


def delete_whatsapp_message(
    message_text: str = "",
    contact: str = "",
    for_everyone: bool = True,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Delete an outgoing WhatsApp message you sent (requires confirmed=True)."""
    if not confirmed:
        raise ValueError(
            "Confirmation required before deleting a WhatsApp message. Ask the user to confirm first."
        )

    hwnd = _ensure_whatsapp_chat_open(contact)
    label, (left, top, right, bottom) = _find_whatsapp_message_bubble(
        hwnd,
        message_text=message_text,
        outgoing_only=True,
    )
    cx = int(left + max(16, (right - left) // 3))
    cy = int((top + bottom) // 2)
    _win32_right_click(cx, cy)
    time.sleep(0.28)

    delete_clicked = _click_whatsapp_menu_item(hwnd, ("delete", "delete message"))
    if not delete_clicked:
        try:
            keyboard.press_hotkey("esc")
        except Exception:
            pass
        raise RuntimeError("Could not find 'Delete' in the WhatsApp message context menu.")

    time.sleep(0.32)
    scope_labels = ("delete for everyone", "delete for me") if for_everyone else ("delete for me",)
    scope_clicked = _click_whatsapp_menu_item(hwnd, scope_labels)
    if not scope_clicked:
        raise RuntimeError("Opened Delete menu, but could not confirm 'Delete for everyone' / 'Delete for me'.")

    return {
        "application": "WhatsApp",
        "deleted": True,
        "scope": scope_clicked,
        "message": label[:160],
    }
