from __future__ import annotations

import ctypes
from datetime import datetime
from pathlib import Path
from typing import Any

import win32clipboard
import win32con
from PIL import ImageGrab

from backend.tools.files import get_screenshots_dir, resolve_safe_path
from backend.tools.keyboard import (
    INPUT_KEYBOARD,
    KEYEVENTF_KEYUP,
    _INPUT,
    _INPUT_UNION,
    _KEYBDINPUT,
    _key_pair,
    _send_inputs,
    focus_window,
)


KEYEVENTF_EXTENDEDKEY = 0x0001

MEDIA_KEYS: dict[str, int] = {
    "play_pause": 0xB3,   # VK_MEDIA_PLAY_PAUSE
    "play": 0xB3,
    "pause": 0xB3,
    "next": 0xB0,         # VK_MEDIA_NEXT_TRACK
    "previous": 0xB1,     # VK_MEDIA_PREV_TRACK
    "prev": 0xB1,
    "mute": 0xAD,         # VK_VOLUME_MUTE
    "volume_down": 0xAE,  # VK_VOLUME_DOWN
    "volume_up": 0xAF,    # VK_VOLUME_UP
}


def _send_extended_vk(vk: int) -> None:
    """Send a hardware/media virtual key with extended-key flag + scan code for Windows 11."""
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0)
    down = _INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(
                wVk=vk,
                wScan=scan,
                dwFlags=KEYEVENTF_EXTENDEDKEY,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    up = _INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(
                wVk=vk,
                wScan=scan,
                dwFlags=KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    _send_inputs([down, up])


def media_control(action: str, steps: int = 3, target_app: str = "") -> dict[str, Any]:
    """Control Windows media playback or volume; uses YouTube 'k' shortcut when YouTube is targeted."""
    key = action.strip().lower().replace(" ", "_")
    vk = MEDIA_KEYS.get(key)
    if vk is None:
        supported = ", ".join(sorted(MEDIA_KEYS.keys()))
        raise ValueError(f"Unsupported media action '{action}'. Supported: {supported}.")

    # If YouTube is active or open, focus YouTube and press 'k'
    if key in ("play_pause", "play", "pause") and target_app.strip().lower() == "youtube":
        if focus_window("YouTube", wait_seconds=0.5):
            _send_inputs(_key_pair(vk=ord("K")))
            return {"action": key, "method": "youtube_k", "steps": 1}

    # If Spotify is targeted, focus Spotify.exe or send extended media key
    if key in ("play_pause", "play", "pause") and target_app.strip().lower() == "spotify":
        _send_extended_vk(vk)
        return {"action": key, "method": "extended_media_key", "steps": 1}

    # If YouTube is open in the browser and no target app was explicitly requested
    if key in ("play_pause", "play", "pause") and not target_app:
        if focus_window("- YouTube", wait_seconds=0.25):
            _send_inputs(_key_pair(vk=ord("K")))
            return {"action": key, "method": "youtube_k", "steps": 1}

    repeat = max(1, min(int(steps), 15)) if key in ("volume_up", "volume_down") else 1
    for _ in range(repeat):
        _send_extended_vk(vk)

    return {"action": key, "method": "extended_media_key", "steps": repeat}


def get_clipboard() -> dict[str, Any]:
    """Read plain Unicode text from the Windows clipboard."""
    win32clipboard.OpenClipboard()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            text = str(win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT))
        else:
            text = ""
    finally:
        win32clipboard.CloseClipboard()
    return {"text": text[:4000], "length": len(text)}


def set_clipboard(text: str) -> dict[str, Any]:
    """Copy text onto the Windows clipboard."""
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    return {"copied_chars": len(text)}


def take_screenshot(
    filename: str = "",
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """Capture a full-screen PNG into the user's Pictures/Peter_pool_screenshots folder."""
    clean_name = filename.strip()
    if allowed_dirs is None:
        shots_dir = get_screenshots_dir()
        if not clean_name:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            leaf = f"screenshot_{stamp}.png"
        else:
            leaf = Path(clean_name).name
        if not leaf.lower().endswith(".png"):
            leaf = f"{leaf}.png"
        target = (shots_dir / leaf).resolve()
        if not target.is_relative_to(shots_dir):
            raise PermissionError(f"Invalid screenshot filename '{filename}'.")
    else:
        if not clean_name:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            clean_name = f"screenshots/screenshot_{stamp}.png"
        elif "/" not in clean_name and "\\" not in clean_name:
            clean_name = f"screenshots/{clean_name}"
        if not clean_name.lower().endswith(".png"):
            clean_name = f"{clean_name}.png"
        target = resolve_safe_path(clean_name, allowed_dirs=allowed_dirs)
        target.parent.mkdir(parents=True, exist_ok=True)

    img = ImageGrab.grab()
    img.save(target, format="PNG")
    return {"path": str(target), "folder": str(target.parent), "width": img.width, "height": img.height}


def switch_window(title: str) -> dict[str, Any]:
    """Bring an open desktop window matching title to the foreground."""
    if not title.strip():
        raise ValueError("Window title cannot be empty.")
    focused = focus_window(title, wait_seconds=1.5)
    return {"title": title, "focused": focused}
