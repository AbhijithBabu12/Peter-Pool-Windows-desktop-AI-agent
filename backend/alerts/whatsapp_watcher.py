from __future__ import annotations

import hashlib
import re
from typing import Any

import win32api
import win32con
import win32gui
import win32process

try:
    import psutil
except ImportError:  # pragma: no cover - optional in stripped test env
    psutil = None  # type: ignore[assignment]

from backend.tools import uia_helpers, whatsapp_actions


_UNREAD_RE = re.compile(
    r"(?:,\s*|\s+)(\d+\s+unread(?:\s+messages?)?|unread(?:\s+message)?)\b",
    re.IGNORECASE,
)

_CLOCK_TIME_RE = re.compile(r"\b(\d{1,2}:\d{2}(?:\s*(?:am|pm))?)\b", re.IGNORECASE)

_IGNORED_PREVIEWS = {
    "",
    "this message was deleted",
    "you deleted this message",
    "typing...",
    "recording audio...",
    "pinned chat",
    "muted chat",
    "view status",
}


def _pid_process_name(pid: int) -> str:
    if psutil is not None:
        try:
            return psutil.Process(pid).name().lower()
        except Exception:
            pass
    try:
        handle = win32api.OpenProcess(
            win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
        try:
            exe = win32process.GetModuleFileNameEx(handle, 0)
            return exe.rsplit("\\", 1)[-1].lower()
        finally:
            win32api.CloseHandle(handle)
    except Exception:
        return ""


def _whatsapp_process_running() -> bool:
    if psutil is not None:
        for proc in psutil.process_iter(["name"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if name in ("whatsapp.exe", "whatsapp.root.exe"):
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return False

    found = False

    def _cb(hwnd: int, _extra: Any) -> bool:
        nonlocal found
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if _pid_process_name(pid) in ("whatsapp.exe", "whatsapp.root.exe"):
                found = True
                return False
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass
    return found


def _find_whatsapp_webview_hwnd() -> int | None:
    """Locate WhatsApp's Chrome_WidgetWin_1 WebView2 HWND (works even when hidden in tray)."""
    candidates: list[tuple[int, int]] = []

    def _cb(hwnd: int, _extra: Any) -> bool:
        try:
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            cls = win32gui.GetClassName(hwnd)
            if title != "WhatsApp" and cls != "WinUIDesktopWin32WindowClass":
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            pname = _pid_process_name(pid)
        except Exception:
            return True

        if cls == "Chrome_WidgetWin_1" and title == "WhatsApp" and pname in (
            "msedgewebview2.exe",
            "whatsapp.exe",
            "whatsapp.root.exe",
        ):
            # Prefer visible WebView2 window if both exist, otherwise accept tray-hidden WebView2
            vis_rank = 0 if win32gui.IsWindowVisible(hwnd) else 1
            candidates.append((vis_rank, hwnd))
        elif pname in ("whatsapp.exe", "whatsapp.root.exe") and title == "WhatsApp":
            vis_rank = 2 if win32gui.IsWindowVisible(hwnd) else 3
            candidates.append((vis_rank, hwnd))
        return True

    win32gui.EnumWindows(_cb, None)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def parse_whatsapp_sidebar_row(raw_name: str) -> dict[str, Any] | None:
    """Parse a WhatsApp Desktop sidebar row string into sender, preview, and unread flag."""
    text = re.sub(r"\s+", " ", (raw_name or "")).strip()
    if not text:
        return None

    low = text.lower()
    if low in (
        "chats",
        "all",
        "unread",
        "favourites",
        "favorites",
        "groups",
        "new list",
        "chat filters",
        "archived",
        "locked chats",
        "pinned chat",
        "muted chat",
        "view status",
    ):
        return None

    unread_match = _UNREAD_RE.search(text)
    is_unread = bool(unread_match)
    cleaned_for_sender = _UNREAD_RE.sub(" ", text)
    sender = whatsapp_actions.extract_whatsapp_title(cleaned_for_sender).strip(" ,:-•")
    if not sender or len(sender) < 1:
        return None

    # Extract message preview after sender / timestamp / unread badge / pinned suffix
    tail = cleaned_for_sender[len(sender) :].strip(" ,:-•")
    clock_match = _CLOCK_TIME_RE.match(tail)
    clock_time = clock_match.group(1).lower() if clock_match else ""
    tail = re.sub(
        r"^(?:\d{1,2}:\d{2}(?:\s*(?:am|pm))?|yesterday|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s*",
        "",
        tail,
        flags=re.IGNORECASE,
    ).strip()
    tail = re.sub(r"\s+(?:pinned chat|muted chat)$", "", tail, flags=re.IGNORECASE).strip()

    return {
        "sender": sender[:100],
        "preview": tail[:240],
        "clock_time": clock_time,
        "unread": is_unread,
        "raw": text[:300],
    }


def _looks_like_outgoing_or_noise(preview: str) -> bool:
    low = re.sub(r"\s+", " ", (preview or "")).strip().lower()
    if low in _IGNORED_PREVIEWS:
        return True
    if low.startswith(("you:", "you :", "you reacted", "you deleted")):
        return True
    if low.endswith(("typing...", "recording audio...")):
        return True
    return False


class WhatsAppWatcher:
    """Non-intrusive WhatsApp Desktop watcher using WebView2 UIA inspection (works even when hidden in tray)."""

    def __init__(self) -> None:
        self._chat_state: dict[str, tuple[str, bool, str]] = {}
        self._baseline_done: bool = False
        self.app_running: bool = False
        self.app_visible: bool = False
        self.last_error: str = ""

    def _scan_sidebar_rows(self) -> list[str]:
        if not _whatsapp_process_running():
            self.app_running = False
            self.app_visible = False
            return []

        hwnd = _find_whatsapp_webview_hwnd()
        if not hwnd or not win32gui.IsWindow(hwnd):
            self.app_running = False
            self.app_visible = False
            return []
        self.app_running = True
        self.app_visible = bool(win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd))

        try:
            win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
        except Exception:
            return []
        if win_right - win_left < 200 or win_bottom - win_top < 200:
            return []

        sidebar_max_x = win_left + int((win_right - win_left) * 0.48)
        best_by_sender: dict[str, tuple[int, str, tuple[int, int]]] = {}
        muted_y_ranges: list[tuple[int, int]] = []

        with uia_helpers.uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            cond = whatsapp_actions.uia_whatsapp_sidebar_condition(uia_mod, uia)
            els = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            row_types = {uia_mod.UIA_DataItemControlTypeId, uia_mod.UIA_ListItemControlTypeId}
            total = min(int(els.Length), 300)
            for i in range(total):
                try:
                    el = els.GetElement(i)
                    if el.CurrentControlType not in row_types:
                        continue
                    name = (el.CurrentName or "").strip()
                    if not name:
                        continue
                    rect = el.CurrentBoundingRectangle
                except Exception:
                    continue

                if rect.right <= win_left or rect.left >= sidebar_max_x:
                    continue
                if rect.top < win_top + 140 or rect.top > win_top + 1400:
                    continue

                if name.lower() == "muted chat":
                    muted_y_ranges.append((rect.top, rect.bottom))
                    continue

                # Full chat row wrappers start near the left edge of the chat list (x <= win_left + 140)
                parsed = parse_whatsapp_sidebar_row(name)
                if not parsed:
                    continue
                sender_key = parsed["sender"].lower()
                existing = best_by_sender.get(sender_key)
                if existing is None or len(name) > len(existing[1]):
                    best_by_sender[sender_key] = (rect.top, name, (rect.top, rect.bottom))
                if len(best_by_sender) >= 25:
                    break

        rows: list[str] = []
        ordered = sorted(best_by_sender.values(), key=lambda item: item[0])
        for _top, raw_name, (r_top, r_bot) in ordered:
            is_muted = any(m_top >= r_top - 4 and m_bot <= r_bot + 4 for m_top, m_bot in muted_y_ranges)
            if is_muted:
                continue
            rows.append(raw_name)
        return rows

    def poll(self) -> list[dict[str, Any]]:
        try:
            raw_rows = self._scan_sidebar_rows()
            self.last_error = ""
        except Exception as exc:
            self.last_error = str(exc)[:200]
            return []

        events: list[dict[str, Any]] = []
        for raw in raw_rows:
            parsed = parse_whatsapp_sidebar_row(raw)
            if not parsed:
                continue

            sender = parsed["sender"]
            sender_key = sender.lower()
            preview = parsed["preview"]
            clock_time = parsed.get("clock_time") or ""
            is_unread = bool(parsed["unread"])

            prev = self._chat_state.get(sender_key)
            self._chat_state[sender_key] = (preview, is_unread, clock_time)

            if not self._baseline_done:
                continue

            if _looks_like_outgoing_or_noise(preview) and not is_unread:
                continue

            changed = False
            if is_unread and (prev is None or prev[0] != preview or not prev[1] or (clock_time and prev[2] != clock_time)):
                changed = True
            elif prev is not None and preview and prev[0] != preview:
                changed = True
            elif prev is not None and preview and clock_time and prev[2] and prev[2] != clock_time:
                # Same message text (e.g. "Hi") arrived at a new clock timestamp
                changed = True
            elif prev is None and preview and not _looks_like_outgoing_or_noise(preview):
                # Brand new chat appeared at top of list after baseline
                changed = True

            if not changed:
                continue

            title = preview or "New WhatsApp message"
            sig = hashlib.sha1(parsed["raw"].encode("utf-8", errors="ignore")).hexdigest()[:20]
            events.append(
                {
                    "source": "whatsapp",
                    "external_id": f"wa_uia:{sig}",
                    "sender": sender,
                    "title": title,
                    "body": "",
                }
            )

        if self.app_running and raw_rows:
            self._baseline_done = True
        if len(self._chat_state) > 250:
            keys = list(self._chat_state.keys())[-150:]
            self._chat_state = {k: self._chat_state[k] for k in keys}
        return events
