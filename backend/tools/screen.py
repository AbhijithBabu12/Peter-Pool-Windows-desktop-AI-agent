from __future__ import annotations

import base64
import io
import json
import re
from typing import Any

import win32con
import win32gui
from openai import OpenAI
from PIL import Image, ImageDraw, ImageFilter, ImageGrab

from backend.config import get_settings
from backend.llm.model_router import PROVIDER_PRESETS
from backend.tools import desktop, keyboard, uia_helpers


_SKIP_TITLES = frozenset({
    "peter pool",
    "peter pool island",
    "program manager",
    "windows input experience",
    "",
})


def _sanitize_plain_text(text: str) -> str:
    """Strip Markdown (**bold**, fenced code blocks, headers, '*' bullets) for crisp plain-text HUD output."""
    cleaned = re.sub(r"^\s*```[a-zA-Z0-9_-]*\s*\n?", "", text.strip())
    cleaned = re.sub(r"\n?```\s*$", "", cleaned)
    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", cleaned)
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__(.+?)__", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"^\s*#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*\*\s+", "• ", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\*{2,}", "", cleaned)
    return cleaned.strip()


_DEFAULT_VISION_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.1-pro-preview",
)


def _gemini_vision_candidates(cfg: Any, prefer_smart: bool = False) -> list[str]:
    """Return ordered live Gemini vision/OCR models with gemini-3-flash-preview as default."""
    ordered: list[str] = []
    ocr_pref = str(getattr(cfg, "ocr_model", "") or "").strip()
    if ocr_pref and "gemini" in ocr_pref.lower():
        ordered.append(ocr_pref)
    for m in _DEFAULT_VISION_MODELS:
        if m not in ordered:
            ordered.append(m)
    smart = str(getattr(cfg, "smart_llm_model", "") or "").strip()
    if prefer_smart and smart and "gemini" in smart.lower() and smart not in ordered:
        ordered.insert(1 if ordered else 0, smart)
    return ordered


def _call_vision_chat(
    client: OpenAI,
    *,
    provider: str,
    model_name: str,
    messages: list[dict[str, Any]],
    max_tokens: int,
    temperature: float,
) -> str:
    """Invoke a multimodal chat completion, keeping Gemini 3 reasoning fast and concise."""
    kwargs: dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    low = model_name.lower()
    if provider == "gemini" and low.startswith(("gemini-3",)) and "lite" not in low:
        kwargs["reasoning_effort"] = "low"
    try:
        resp = client.chat.completions.create(**kwargs)
    except Exception as exc:
        if "reasoning_effort" in kwargs and "reasoning_effort" in str(exc).lower():
            kwargs.pop("reasoning_effort", None)
            resp = client.chat.completions.create(**kwargs)
        else:
            raise
    return (resp.choices[0].message.content or "").strip()


def _get_peter_pool_overlay_rects() -> list[tuple[int, int, int, int]]:
    """Return screen rects of Peter Pool's own floating Overlay / Island windows."""
    rects: list[tuple[int, int, int, int]] = []

    def _cb(hwnd: int, _extra: Any) -> bool:
        if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
            title = (win32gui.GetWindowText(hwnd) or "").strip().lower()
            if title in ("peter pool", "peter pool island"):
                try:
                    l, t, r, b = win32gui.GetWindowRect(hwnd)
                    if (r - l) > 40 and (b - t) > 20 and (r - l) < 900:
                        rects.append((int(l), int(t), int(r), int(b)))
                except Exception:
                    pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass
    return rects


def _point_in_rects(x: int, y: int, rects: list[tuple[int, int, int, int]]) -> bool:
    return any(l <= x <= r and t <= y <= b for l, t, r, b in rects)


def _get_visible_window_titles(limit: int = 10) -> list[str]:
    """List top visible non-assistant application windows in Z-order for surroundings awareness."""
    titles: list[str] = []
    seen: set[str] = set()
    cur = win32gui.GetTopWindow(0)
    while cur and len(titles) < limit:
        if win32gui.IsWindowVisible(cur) and not win32gui.IsIconic(cur):
            title = (win32gui.GetWindowText(cur) or "").strip()
            low = title.lower()
            if low not in _SKIP_TITLES and low not in seen:
                try:
                    l, t, r, b = win32gui.GetWindowRect(cur)
                    if (r - l) > 160 and (b - t) > 90:
                        seen.add(low)
                        titles.append(title)
                except Exception:
                    pass
        cur = win32gui.GetWindow(cur, win32con.GW_HWNDNEXT)
    return titles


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

    cur = win32gui.GetTopWindow(0)
    while cur:
        if win32gui.IsWindowVisible(cur) and not win32gui.IsIconic(cur):
            title = (win32gui.GetWindowText(cur) or "").strip()
            low = title.lower()
            if low not in _SKIP_TITLES:
                try:
                    l, t, r, b = win32gui.GetWindowRect(cur)
                    if (r - l) > 120 and (b - t) > 80:
                        return cur
                except Exception:
                    pass
        cur = win32gui.GetWindow(cur, win32con.GW_HWNDNEXT)

    fg = win32gui.GetForegroundWindow()
    return fg if fg else None


def _classify_region(
    cx: int,
    cy: int,
    win_rect: tuple[int, int, int, int],
) -> str:
    l, t, r, b = win_rect
    w = max(1, r - l)
    h = max(1, b - t)
    if cy <= t + min(185, int(h * 0.24)):
        return "top-bar"
    if cy >= b - 60:
        return "bottom"
    if cx <= l + int(w * 0.24):
        return "sidebar"
    return "main"


def read_ui_elements(window_title: str = "", max_items: int = 90) -> dict[str, Any]:
    """Read structured interactive controls & visible labels (with region tags) via UIA."""
    hwnd = _resolve_target_hwnd(window_title)
    if not hwnd:
        return {"window_title": "", "window_rect": [0, 0, 0, 0], "elements": [], "count": 0}

    title = (win32gui.GetWindowText(hwnd) or "").strip()
    try:
        win_rect = win32gui.GetWindowRect(hwnd)
    except Exception:
        win_rect = (0, 0, 1536, 864)

    overlay_rects = _get_peter_pool_overlay_rects()
    raw_elements: list[tuple[int, int, dict[str, Any]]] = []
    seen: set[tuple[str, str]] = set()

    try:
        with uia_helpers.uia_session() as (uia_mod, uia):
            root = uia.ElementFromHandle(hwnd)
            type_map = {
                uia_mod.UIA_ButtonControlTypeId: "button",
                uia_mod.UIA_EditControlTypeId: "input",
                uia_mod.UIA_TabItemControlTypeId: "tab",
                uia_mod.UIA_MenuItemControlTypeId: "menu",
                uia_mod.UIA_HyperlinkControlTypeId: "link",
                uia_mod.UIA_ListItemControlTypeId: "item",
                uia_mod.UIA_DataItemControlTypeId: "row",
                uia_mod.UIA_TextControlTypeId: "text",
                uia_mod.UIA_CustomControlTypeId: "control",
            }
            type_ids = list(type_map.keys())
            cond = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, type_ids[0])
            for tid in type_ids[1:]:
                nxt = uia.CreatePropertyCondition(uia_mod.UIA_ControlTypePropertyId, tid)
                cond = uia.CreateOrCondition(cond, nxt)

            els = root.FindAll(uia_mod.TreeScope_Descendants, cond)
            limit = min(int(els.Length), 900)
            for i in range(limit):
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
                    cx = int((r.left + r.right) // 2)
                    cy = int((r.top + r.bottom) // 2)
                    if _point_in_rects(cx, cy, overlay_rects):
                        continue
                    key = (kind, name[:120].lower())
                    if key in seen:
                        continue
                    seen.add(key)
                    region = _classify_region(cx, cy, win_rect)
                    raw_elements.append(
                        (
                            cy,
                            cx,
                            {
                                "kind": kind,
                                "region": region,
                                "text": name[:140],
                                "center": [cx, cy],
                            },
                        )
                    )
                except Exception:
                    continue
    except Exception:
        pass

    raw_elements.sort(key=lambda entry: (entry[0], entry[1]))
    elements = [item[2] for item in raw_elements[:max_items]]
    return {
        "window_title": title,
        "window_rect": list(win_rect),
        "elements": elements,
        "count": len(elements),
    }


def _capture_screen_jpeg_b64() -> tuple[str, int, int]:
    """Capture screen and blur out Peter Pool's floating overlay so vision reads the real workspace."""
    img = ImageGrab.grab()
    orig_w, orig_h = img.width, img.height
    if img.mode != "RGB":
        img = img.convert("RGB")

    for l, t, r, b in _get_peter_pool_overlay_rects():
        box = (max(0, l), max(0, t), min(orig_w, r), min(orig_h, b))
        if box[2] > box[0] and box[3] > box[1]:
            patch = img.crop(box).filter(ImageFilter.GaussianBlur(radius=18))
            img.paste(patch, box[:2])
            draw = ImageDraw.Draw(img)
            draw.rectangle(box, outline=(60, 60, 68), width=1)

    img.thumbnail((1280, 1280))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode("ascii"), orig_w, orig_h


def _analyze_screen_with_vision(
    question: str,
    window_title: str,
    elements: list[dict[str, Any]],
    image_b64: str,
    open_windows: list[str] | None = None,
) -> tuple[str | None, str | None]:
    """Send compressed screenshot + surroundings + UIA hints to Gemini Vision for plain-text understanding."""
    cfg = get_settings()
    gemini_keys = cfg.resolved_gemini_keys()
    if not gemini_keys:
        return None, None

    candidates = _gemini_vision_candidates(cfg, prefer_smart=True)

    uia_lines = "\n".join(
        f"- [{item.get('region', 'main')} | {item['kind']}] {item['text']}"
        for item in elements[:40]
    ) or "(none captured)"
    win_list = ", ".join(open_windows or []) or window_title or "Unknown"

    user_prompt = (
        f"Primary window under inspection: {window_title or 'Desktop'}\n"
        f"Other visible open windows on PC: {win_list}\n"
        f"User question/task: {question.strip() or 'Explain what is visible on screen, including the main app/website, top navigation/tabs, surrounding open windows, and key actions available.'}\n"
        f"Structured UI elements (grouped from top bar downward):\n{uia_lines}"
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
                raw = _call_vision_chat(
                    client,
                    provider="gemini",
                    model_name=model_name,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You are Peter Pool's screen reader. Output clean plain text ONLY — NEVER use markdown formatting like **, *, #, or backticks; use simple dashes '-' if listing points. "
                                "Focus strictly on the user's actual open app/website, top bar tabs/buttons, and surrounding windows. Completely ignore any blurred top-center assistant overlay box. "
                                "Only state app names, text, buttons, or icons you can clearly verify from the image or window list; never guess unreadable taskbar icons."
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
                    max_tokens=420,
                    temperature=0.1,
                )
                if raw:
                    return _sanitize_plain_text(raw), model_name
            except Exception:
                continue
    return None, None


def _locate_element_via_vision(
    label: str,
    window_title: str,
    image_b64: str,
    orig_w: int,
    orig_h: int,
) -> tuple[int, int, str] | None:
    """Fallback visual coordinate grounding (0-1000 grid) for custom/canvas/web buttons."""
    cfg = get_settings()
    gemini_keys = cfg.resolved_gemini_keys()
    if not gemini_keys or orig_w <= 0 or orig_h <= 0:
        return None

    candidates = _gemini_vision_candidates(cfg, prefer_smart=True)

    overlay_rects = _get_peter_pool_overlay_rects()
    prompt = (
        f"Target window: {window_title or 'Active Window'}\n"
        f"Find the UI button, link, tab, icon, or top-bar control described as: '{label}'.\n"
        "Ignore the blurred center assistant overlay box.\n"
        'Return ONLY JSON with normalized 0-1000 coordinates relative to the full image: '
        '{"found": true/false, "x": <0..1000>, "y": <0..1000>, "element": "<short label>"}'
    )

    for gemini_key in gemini_keys:
        client = OpenAI(
            base_url=PROVIDER_PRESETS["gemini"]["url"],
            api_key=gemini_key,
            timeout=15.0,
            max_retries=0,
        )
        for model_name in candidates:
            try:
                raw = _call_vision_chat(
                    client,
                    provider="gemini",
                    model_name=model_name,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                                },
                            ],
                        }
                    ],
                    max_tokens=120,
                    temperature=0.0,
                )
                fenced = re.search(r"\{.*\}", raw, flags=re.DOTALL)
                data = json.loads(fenced.group(0) if fenced else raw)
                if not data.get("found"):
                    continue
                nx = float(data["x"])
                ny = float(data["y"])
                if not (0.0 <= nx <= 1000.0 and 0.0 <= ny <= 1000.0):
                    continue
                px = int(round((nx / 1000.0) * orig_w))
                py = int(round((ny / 1000.0) * orig_h))
                if _point_in_rects(px, py, overlay_rects):
                    continue
                return px, py, str(data.get("element") or label).strip()
            except Exception:
                continue
    return None


def read_screen(
    question: str = "",
    window_title: str = "",
    include_vision: bool = True,
) -> dict[str, Any]:
    """Read & understand the screen behind Peter Pool via Windows UIA + surroundings + Gemini Vision."""
    uia_info = read_ui_elements(window_title=window_title, max_items=90)
    open_windows = _get_visible_window_titles()
    summary_lines = [
        f"- [{e.get('region', 'main')} | {e['kind']}] {e['text']}"
        for e in uia_info["elements"][:22]
    ]
    uia_summary = (
        f"Active window: {uia_info['window_title'] or 'Unknown'}\n"
        + (f"Other open windows: {', '.join(open_windows[:6])}\n" if open_windows else "")
        + "\n".join(summary_lines)
        if summary_lines
        else f"Active window: {uia_info['window_title'] or 'Desktop'} (no UIA labels extracted)"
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
                open_windows=open_windows,
            )
        except Exception:
            pass

    return {
        "window_title": uia_info["window_title"],
        "open_windows": open_windows,
        "screen_size": [width, height] if width else None,
        "vision_used": bool(vision_summary),
        "vision_model": vision_model,
        "summary": vision_summary or uia_summary,
        "ui_elements": uia_info["elements"][:45],
    }


def click_screen_element(label: str, window_title: str = "") -> dict[str, Any]:
    """Find a visible button/tab/link/element via UIA (or Vision fallback) and click it cleanly."""
    raw_label = label.strip()
    if not raw_label:
        raise ValueError("Element label cannot be empty.")

    prefer_top_bar = bool(re.search(r"\b(?:top\s*bar|navbar|header|tab|menu\s*bar)\b", raw_label, flags=re.I))
    clean_needle = re.sub(
        r"\b(?:the|button|tab|link|icon|option|item|in\s+(?:the\s+)?top\s*bar|on\s+(?:the\s+)?top|in\s+header|on\s+screen)\b",
        " ",
        raw_label.lower(),
    )
    clean_needle = re.sub(r"\s+", " ", clean_needle).strip() or raw_label.lower()

    uia_info = read_ui_elements(window_title=window_title, max_items=90)
    overlay_rects = _get_peter_pool_overlay_rects()

    scored_uia: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    tokens = [t for t in clean_needle.split() if len(t) >= 2] or [clean_needle]
    for el in uia_info["elements"]:
        text_low = el["text"].lower()
        cx, cy = el["center"]
        if _point_in_rects(cx, cy, overlay_rects):
            continue
        exact = 1 if text_low == clean_needle else 0
        sub = 1 if clean_needle in text_low else 0
        tok_hits = sum(1 for t in tokens if t in text_low)
        if not exact and not sub and tok_hits < len(tokens):
            continue
        region_bonus = 1 if (prefer_top_bar and el.get("region") == "top-bar") else 0
        kind_bonus = 1 if el.get("kind") in ("button", "link", "tab", "menu") else 0
        scored_uia.append(
            ((exact * 10 + sub * 5 + region_bonus * 4 + kind_bonus * 2, -len(text_low), -cy), el)
        )

    if scored_uia:
        scored_uia.sort(key=lambda item: item[0], reverse=True)
        chosen = scored_uia[0][1]
        if uia_info["window_title"]:
            desktop.switch_window(uia_info["window_title"])
        cx, cy = chosen["center"]
        uia_helpers.win32_click(cx, cy)
        return {
            "clicked": chosen["text"],
            "kind": chosen["kind"],
            "region": chosen.get("region", "main"),
            "method": "uia",
            "coordinates": [cx, cy],
            "window_title": uia_info["window_title"],
        }

    # Vision coordinate grounding fallback for web/canvas/unlabelled UI elements
    try:
        b64, orig_w, orig_h = _capture_screen_jpeg_b64()
        located = _locate_element_via_vision(
            label=raw_label,
            window_title=uia_info["window_title"],
            image_b64=b64,
            orig_w=orig_w,
            orig_h=orig_h,
        )
        if located is not None:
            px, py, elem_name = located
            if uia_info["window_title"]:
                desktop.switch_window(uia_info["window_title"])
            uia_helpers.win32_click(px, py)
            return {
                "clicked": elem_name,
                "kind": "visual",
                "method": "vision",
                "coordinates": [px, py],
                "window_title": uia_info["window_title"],
            }
    except Exception:
        pass

    raise ValueError(
        f"Could not find UI element '{label}' in '{uia_info['window_title'] or 'active window'}'."
    )


_OCR_SYSTEM_PROMPT = (
    "You are Peter Pool's OCR and image assistant. Output clean plain text ONLY — NEVER use Markdown "
    "like **, *, #, or backticks. Extract every character and line of legible text verbatim (preserving "
    "quotes, punctuation, numbers, casing, line breaks, and column alignment), then add at most one "
    "brief plain-text summary sentence only if the image also has non-text visual context."
)

_VISION_SYSTEM_PROMPT = (
    "You are Peter Pool's visual image assistant. Output clean plain text ONLY — NEVER use Markdown "
    "like **, *, #, or backticks. Answer the user's question accurately from the image and extract any "
    "relevant text, code, numbers, or UI labels verbatim."
)


def _encode_uploaded_image(image_bytes: bytes) -> tuple[str, str, int, int]:
    """Decode arbitrary image bytes, keep crisp PNG (or high-quality JPEG if huge), and return (b64, mime, w, h)."""
    if not image_bytes:
        raise ValueError("Uploaded image payload is empty.")
    try:
        with Image.open(io.BytesIO(image_bytes)) as src:
            orig_w, orig_h = src.size
            if orig_w <= 0 or orig_h <= 0:
                raise ValueError("Invalid image dimensions.")
            img = src.convert("RGB") if src.mode != "RGB" else src.copy()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Unsupported or corrupted image file: {exc}") from exc

    if max(orig_w, orig_h) < 360:
        img = img.resize((orig_w * 2, orig_h * 2), Image.Resampling.LANCZOS)
    elif max(orig_w, orig_h) > 2400:
        img.thumbnail((2400, 2400), Image.Resampling.LANCZOS)

    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG", optimize=True)
    png_data = png_buf.getvalue()
    if len(png_data) <= 3_500_000:
        return base64.b64encode(png_data).decode("ascii"), "image/png", orig_w, orig_h

    jpg_buf = io.BytesIO()
    img.save(jpg_buf, format="JPEG", quality=94)
    return base64.b64encode(jpg_buf.getvalue()).decode("ascii"), "image/jpeg", orig_w, orig_h


def analyze_image_bytes(
    image_bytes: bytes,
    prompt: str = "",
    mode: str = "auto",
) -> dict[str, Any]:
    """Extract text (OCR) and answer questions on dropped/pasted/uploaded images via Gemini or Groq Vision."""
    b64, mime_type, orig_w, orig_h = _encode_uploaded_image(image_bytes)
    clean_prompt = prompt.strip()
    is_ocr = mode.strip().lower() == "ocr" or not clean_prompt or bool(
        re.search(r"\b(?:ocr|extract\s+text|read\s+(?:this|text)|transcribe)\b", clean_prompt, re.IGNORECASE)
    )
    sys_msg = _OCR_SYSTEM_PROMPT if is_ocr else _VISION_SYSTEM_PROMPT
    user_msg = (
        clean_prompt
        if clean_prompt
        else "Extract all visible text verbatim (OCR) and briefly note what the image shows."
    )

    cfg = get_settings()
    provider_attempts: list[tuple[str, str, str, list[str]]] = []

    gemini_keys = cfg.resolved_gemini_keys()
    if gemini_keys:
        gem_models = _gemini_vision_candidates(cfg, prefer_smart=False)
        for gk in gemini_keys:
            provider_attempts.append(("gemini", PROVIDER_PRESETS["gemini"]["url"], gk, gem_models))

    groq_keys = cfg.resolved_groq_keys()
    if groq_keys:
        groq_models = [
            "qwen/qwen3.8-27b",
            "meta-llama/llama-4-scout-17b-16e-instruct",
        ]
        for k in groq_keys:
            provider_attempts.append(("groq", PROVIDER_PRESETS["groq"]["url"], k, groq_models))

    if not provider_attempts:
        raise RuntimeError("Image OCR requires a Gemini or Groq API key configured in .env.")

    for prov, base_url, api_key, models in provider_attempts:
        client = OpenAI(base_url=base_url, api_key=api_key, timeout=25.0, max_retries=0)
        for model_name in dict.fromkeys(models):
            try:
                raw = _call_vision_chat(
                    client,
                    provider=prov,
                    model_name=model_name,
                    messages=[
                        {"role": "system", "content": sys_msg},
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": user_msg},
                                {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                            ],
                        },
                    ],
                    max_tokens=4096,
                    temperature=0.0,
                )
                if raw:
                    return {
                        "reply": _sanitize_plain_text(raw),
                        "model_used": f"{prov} · {model_name}",
                        "width": orig_w,
                        "height": orig_h,
                    }
            except Exception:
                continue

    raise RuntimeError("All configured Vision/OCR providers failed to read this image.")
