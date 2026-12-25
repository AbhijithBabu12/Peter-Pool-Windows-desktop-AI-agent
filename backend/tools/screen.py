from __future__ import annotations

import base64
import io
from typing import Any

import win32con
import win32gui
from openai import OpenAI
from PIL import ImageGrab

from backend.config import get_settings
from backend.llm.model_router import PROVIDER_PRESETS
from backend.tools import app_actions, desktop, keyboard


_SKIP_TITLES = frozenset({
    "peter pool",
    "peter pool island",
    "program manager",
    "windows input experience",
    "",
})


def _resolve_target_hwnd(window_title: str = "") -> int | None:
    """Pick a target window HWND: matched by title or top visible non-Peter-Pool window."""
    needle = window_title.strip().lower()
    if needle:
        matches: list[int] = []

        def _enum_cb(hwnd: int, _extra: Any) -> bool:
            if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
                title = (win32gui.GetWindowText(hwnd) or "").strip()
                if title and needle in title.lower() and title.lower() not in ("peter pool", "peter pool island"):
                    matches.append(hwnd)
            return True

        win32gui.EnumWindows(_enum_cb, None)
        if matches:
            return matches[0]
        if keyboard.focus_window(window_title, wait_seconds=1.0):
            fg = win32gui.GetForegroundWindow()
            return fg if fg else None
        return None

    # Walk Z-order top-down so Peter Pool's own Overlay/Island doesn't hide the user's app
    cur = win32gui.GetTopWindow(0)
    while cur:
        if win32gui.IsWindowVisible(cur) and not win32gui.IsIconic(cur):
            title = (win32gui.GetWindowText(cur) or "").strip()
            low = title.lower()
            if low not in _SKIP_TITLES and "peter pool" not in low:
                try:
                    l, t, r, b = win32gui.GetWindowRect(cur)
                    if (r - l) > 120 and (b - t) > 80:
                        return cur
                except Exception:
                    pass
        cur = win32gui.GetWindow(cur, win32con.GW_HWNDNEXT)

    fg = win32gui.GetForegroundWindow()
    return fg if fg else None


def read_ui_elements(window_title: str = "", max_items: int = 55) -> dict[str, Any]:
    """Read structured interactive controls & visible labels from the active/named window via UIA."""
    hwnd = _resolve_target_hwnd(window_title)
    if not hwnd:
        return {"window_title": "", "elements": [], "count": 0}

    title = (win32gui.GetWindowText(hwnd) or "").strip()
    try:
        win_rect = win32gui.GetWindowRect(hwnd)
    except Exception:
        win_rect = (0, 0, 0, 0)

    elements: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    try:
        with app_actions._uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            type_map = {
                uia_mod.UIA_ButtonControlTypeId: "button",
                uia_mod.UIA_EditControlTypeId: "input",
                uia_mod.UIA_TabItemControlTypeId: "tab",
                uia_mod.UIA_MenuItemControlTypeId: "menu",
                uia_mod.UIA_ListItemControlTypeId: "item",
                uia_mod.UIA_DataItemControlTypeId: "row",
                uia_mod.UIA_HyperlinkControlTypeId: "link",
                uia_mod.UIA_TextControlTypeId: "text",
            }
            type_ids = list(type_map.keys())
            cond = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, type_ids[0])
            for tid in type_ids[1:]:
                nxt = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, tid)
                cond = uia.CreateOrCondition(cond, nxt)

            els = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            limit = min(int(els.Length), 320)
            for i in range(limit):
                if len(elements) >= max_items:
                    break
                try:
                    el = els.GetElement(i)
                    name = (el.CurrentName or "").strip()
                    if not name:
                        continue
                    ct = int(el.CurrentControlType)
                    kind = type_map.get(ct, "control")
                    r = el.CurrentBoundingRectangle
                    w = int(r.right - r.left)
                    h = int(r.bottom - r.top)
                    if w <= 2 or h <= 2 or r.right <= 0 or r.bottom <= 0:
                        continue
                    key = (kind, name[:120].lower())
                    if key in seen:
                        continue
                    seen.add(key)
                    elements.append(
                        {
                            "kind": kind,
                            "text": name[:140],
                            "center": [int((r.left + r.right) // 2), int((r.top + r.bottom) // 2)],
                        }
                    )
                except Exception:
                    continue
    except Exception:
        pass

    return {
        "window_title": title,
        "window_rect": list(win_rect),
        "elements": elements,
        "count": len(elements),
    }


def _capture_screen_jpeg_b64() -> tuple[str, int, int]:
    img = ImageGrab.grab()
    orig_w, orig_h = img.width, img.height
    if img.mode != "RGB":
        img = img.convert("RGB")
    img.thumbnail((1280, 1280))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=78)
    return base64.b64encode(buf.getvalue()).decode("ascii"), orig_w, orig_h


def _analyze_screen_with_vision(
    question: str,
    window_title: str,
    elements: list[dict[str, Any]],
    image_b64: str,
) -> tuple[str | None, str | None]:
    """Send compressed screenshot + UIA hints to Gemini Vision for holistic screen understanding."""
    cfg = get_settings()
    gemini_keys = cfg.resolved_gemini_keys()
    if not gemini_keys:
        return None, None

    candidates: list[str] = []
    if cfg.smart_llm_model and "gemini" in cfg.smart_llm_model.lower():
        candidates.append(cfg.smart_llm_model.strip())
    for fallback_model in ("gemini-2.5-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash"):
        if fallback_model not in candidates:
            candidates.append(fallback_model)

    uia_lines = "\n".join(
        f"- [{item['kind']}] {item['text']}" for item in elements[:25]
    ) or "(none captured)"
    user_prompt = (
        f"Active window behind assistant: {window_title or 'Desktop'}\n"
        f"Question/Task: {question.strip() or 'Summarize everything visible on screen concisely: active app, main content, open chats/pages/media, and obvious next actions.'}\n"
        f"Visible UIA labels:\n{uia_lines}"
    )

    for gemini_key in gemini_keys:
        client = OpenAI(
            base_url=PROVIDER_PRESETS["gemini"]["url"],
            api_key=gemini_key,
            timeout=20.0,
            max_retries=0,
        )
        for model_name in candidates:
            try:
                resp = client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You are Peter Pool's screen reader. Answer directly and accurately based ONLY on what is clearly visible in the screenshot and UIA labels. Be concise."
                            ),
                        },
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": user_prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                                },
                            ],
                        },
                    ],
                    max_tokens=360,
                    temperature=0.1,
                )
                answer = (resp.choices[0].message.content or "").strip()
                if answer:
                    return answer, model_name
            except Exception:
                continue
    return None, None


def read_screen(
    question: str = "",
    window_title: str = "",
    include_vision: bool = True,
) -> dict[str, Any]:
    """Read & understand the current screen via Windows UI Automation + optional Gemini Vision."""
    uia_info = read_ui_elements(window_title=window_title)
    summary_lines = [
        f"[{e['kind']}] {e['text']}" for e in uia_info["elements"][:18]
    ]
    uia_summary = (
        f"Window: {uia_info['window_title'] or 'Unknown'}\n" + "\n".join(summary_lines)
        if summary_lines
        else f"Window: {uia_info['window_title'] or 'Desktop'} (no UIA labels extracted)"
    )

    vision_summary: str | None = None
    vision_model: str | None = None
    width = 0
    height = 0
    if include_vision:
        try:
            b64, width, height = _capture_screen_jpeg_b64()
            vision_summary, vision_model = _analyze_screen_with_vision(
                question=question,
                window_title=uia_info["window_title"],
                elements=uia_info["elements"],
                image_b64=b64,
            )
        except Exception:
            pass

    return {
        "window_title": uia_info["window_title"],
        "screen_size": [width, height] if width else None,
        "vision_used": bool(vision_summary),
        "vision_model": vision_model,
        "summary": vision_summary or uia_summary,
        "ui_elements": uia_info["elements"][:30],
    }


def click_screen_element(label: str, window_title: str = "") -> dict[str, Any]:
    """Find a visible UI control by label via UIA on the active/named window and click it."""
    needle = label.strip().lower()
    if not needle:
        raise ValueError("Element label cannot be empty.")

    uia_info = read_ui_elements(window_title=window_title, max_items=80)
    matches = [
        el
        for el in uia_info["elements"]
        if needle == el["text"].lower() or needle in el["text"].lower()
    ]
    if not matches:
        raise ValueError(
            f"Could not find UI element '{label}' in '{uia_info['window_title'] or 'active window'}'."
        )

    matches.sort(key=lambda item: (0 if item["text"].lower() == needle else 1, len(item["text"])))
    chosen = matches[0]
    if uia_info["window_title"]:
        desktop.switch_window(uia_info["window_title"])
    cx, cy = chosen["center"]
    app_actions._win32_click(cx, cy)
    return {
        "clicked": chosen["text"],
        "kind": chosen["kind"],
        "coordinates": [cx, cy],
        "window_title": uia_info["window_title"],
    }
