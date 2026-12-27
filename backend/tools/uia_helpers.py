from __future__ import annotations

import ctypes
import re
import time
from contextlib import contextmanager
from difflib import SequenceMatcher
from typing import Any, Iterator


def win32_click(x: int, y: int) -> None:
    """Left-click at screen coordinates via user32.dll (zero external dependencies)."""
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    time.sleep(0.03)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP


def win32_right_click(x: int, y: int) -> None:
    """Right-click at screen coordinates via user32.dll to open message context menus."""
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    user32.mouse_event(0x0008, 0, 0, 0, 0)  # MOUSEEVENTF_RIGHTDOWN
    time.sleep(0.03)
    user32.mouse_event(0x0010, 0, 0, 0, 0)  # MOUSEEVENTF_RIGHTUP


@contextmanager
def uia_session() -> Iterator[tuple[Any, Any]]:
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


def phonetic_skeleton(text: str) -> str:
    """Collapse vowels and double consonants so phonetic typos match real titles."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    cleaned = re.sub(r"(.)\1+", r"\1", cleaned)
    cleaned = re.sub(r"[aeiouyh]+", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def fuzzy_text_score(query: str, candidate: str) -> float:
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
    skel_score = SequenceMatcher(None, phonetic_skeleton(q), phonetic_skeleton(c)).ratio()
    return max(token_score * 0.65 + seq_score * 0.35, token_score * 0.55 + skel_score * 0.45)


def contact_name_matches(query: str, candidate: str) -> bool:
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

    return matched_tokens == len(q_tokens)


# Private aliases for backwards compatibility with internal imports/tests
_win32_click = win32_click
_win32_right_click = win32_right_click
_uia_session = uia_session
_phonetic_skeleton = phonetic_skeleton
_fuzzy_text_score = fuzzy_text_score
_contact_name_matches = contact_name_matches
