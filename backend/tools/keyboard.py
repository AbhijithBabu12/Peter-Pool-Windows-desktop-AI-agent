from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

import win32api
import win32con
import win32gui
import win32process


INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MAX_TYPE_CHARS = 1000

# Allowlisted safe editing/navigation hotkeys only
ALLOWED_HOTKEYS: dict[str, tuple[int, ...]] = {
    "enter": (win32con.VK_RETURN,),
    "tab": (win32con.VK_TAB,),
    "escape": (win32con.VK_ESCAPE,),
    "esc": (win32con.VK_ESCAPE,),
    "ctrl+s": (win32con.VK_CONTROL, ord("S")),
    "ctrl+a": (win32con.VK_CONTROL, ord("A")),
    "ctrl+c": (win32con.VK_CONTROL, ord("C")),
    "ctrl+v": (win32con.VK_CONTROL, ord("V")),
    "ctrl+z": (win32con.VK_CONTROL, ord("Z")),
    "ctrl+n": (win32con.VK_CONTROL, ord("N")),
    "ctrl+f": (win32con.VK_CONTROL, ord("F")),
    "ctrl+l": (win32con.VK_CONTROL, ord("L")),
}


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", _KEYBDINPUT),
        ("mi", _MOUSEINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


def _send_inputs(inputs: list[_INPUT]) -> None:
    if not inputs:
        return
    array_type = _INPUT * len(inputs)
    arr = array_type(*inputs)
    ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))


def _key_pair(vk: int = 0, scan: int = 0, flags: int = 0) -> list[_INPUT]:
    return [
        _INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=_KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
            ),
        ),
        _INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=_KEYBDINPUT(
                    wVk=vk,
                    wScan=scan,
                    dwFlags=flags | KEYEVENTF_KEYUP,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        ),
    ]


def _hwnd_matches_process(hwnd: int, target_proc: str) -> bool:
    try:
        _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
        if not pid:
            return False
        handle = win32api.OpenProcess(
            win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ,
            False,
            pid,
        )
        try:
            exe_path = win32process.GetModuleFileNameEx(handle, 0)
            return Path(exe_path).name.lower() == target_proc.lower()
        finally:
            win32api.CloseHandle(handle)
    except Exception:
        return False


def focus_window(
    title_substring: str,
    wait_seconds: float = 3.0,
    process_name: str | None = None,
) -> bool:
    """Wait briefly for a visible window matching title_substring (or process_name) and focus it."""
    needle = title_substring.strip().lower()
    if not needle and not process_name:
        return False

    deadline = time.monotonic() + max(0.0, wait_seconds)
    while True:
        matches: list[int] = []

        def _enum_cb(hwnd: int, _extra: Any) -> bool:
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd) or ""
                title_ok = bool(needle and needle in title.lower())
                proc_ok = bool(process_name and _hwnd_matches_process(hwnd, process_name))
                if title_ok or proc_ok:
                    matches.append(hwnd)
            return True

        win32gui.EnumWindows(_enum_cb, None)
        if matches:
            hwnd = matches[0]
            try:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                fg_hwnd = win32gui.GetForegroundWindow()
                fg_tid = win32process.GetWindowThreadProcessId(fg_hwnd)[0] if fg_hwnd else 0
                cur_tid = win32api.GetCurrentThreadId()
                attached = False
                if fg_tid and fg_tid != cur_tid:
                    try:
                        win32process.AttachThreadInput(cur_tid, fg_tid, True)
                        attached = True
                    except Exception:
                        attached = False
                try:
                    win32gui.BringWindowToTop(hwnd)
                    win32gui.SetForegroundWindow(hwnd)
                finally:
                    if attached:
                        try:
                            win32process.AttachThreadInput(cur_tid, fg_tid, False)
                        except Exception:
                            pass
                time.sleep(0.25)
                return True
            except Exception:
                return False

        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def type_text(
    text: str,
    target_window: str | None = None,
    new_tab: bool = False,
) -> dict[str, Any]:
    """Type Unicode text into the active window using paced SendInput so WinUI apps don't drop keys."""
    if not text:
        raise ValueError("text cannot be empty.")
    if len(text) > MAX_TYPE_CHARS:
        raise ValueError(f"text exceeds maximum length of {MAX_TYPE_CHARS} characters.")

    focused = False
    if target_window:
        focused = focus_window(target_window)

    if new_tab:
        press_hotkey("ctrl+n")
        time.sleep(0.2)

    normalized = text.replace("\r\n", "\n")
    for ch in normalized:
        if ch == "\n":
            _send_inputs(_key_pair(vk=win32con.VK_RETURN))
        elif ch == "\t":
            _send_inputs(_key_pair(vk=win32con.VK_TAB))
        else:
            _send_inputs(_key_pair(scan=ord(ch), flags=KEYEVENTF_UNICODE))
        time.sleep(0.008)

    return {
        "typed_chars": len(normalized),
        "target_window": target_window,
        "window_focused": focused if target_window else None,
        "new_tab": new_tab,
    }


def press_hotkey(hotkey: str, target_window: str | None = None) -> dict[str, Any]:
    """Press an allowlisted keyboard shortcut (e.g. 'ctrl+s', 'enter')."""
    key = hotkey.strip().lower().replace(" ", "")
    vk_combo = ALLOWED_HOTKEYS.get(key)
    if vk_combo is None:
        supported = ", ".join(sorted(ALLOWED_HOTKEYS.keys()))
        raise ValueError(f"Hotkey '{hotkey}' is not allowed. Supported: {supported}.")

    focused = False
    if target_window:
        focused = focus_window(target_window)

    down_inputs = [
        _INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)),
        )
        for vk in vk_combo
    ]
    up_inputs = [
        _INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            ),
        )
        for vk in reversed(vk_combo)
    ]
    _send_inputs(down_inputs + up_inputs)
    return {
        "hotkey": key,
        "target_window": target_window,
        "window_focused": focused if target_window else None,
    }
