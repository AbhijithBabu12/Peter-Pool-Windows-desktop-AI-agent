"""Pure Win32 per-pixel alpha Dynamic Island pill window for Peter Pool.

Compact flat-black capsule pill + Uiverse catraco Mic toggle (with 0.45s
keyframes-fill pop/tilt on toggle) + SkyDive-style transparent floating output
card directly below the pill.
"""

from __future__ import annotations

import ctypes
import math
import textwrap
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from PIL import Image, ImageChops, ImageDraw, ImageFont
import win32api
import win32con
import win32gui


AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
ULW_ALPHA = 0x02
TME_LEAVE = 0x00000002
WM_MOUSELEAVE = 0x02A3
WM_DROPFILES = 0x0233
HTCAPTION = 2
IMAGE_DROP_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".jfif"})
FILE_DROP_EXTS = frozenset({
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".csv", ".tsv", ".log", ".html", ".css", ".sql", ".xml",
    ".sh", ".ps1", ".bat", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs",
    ".docx", ".odt", ".xlsx", ".pptx", ".pdf",
})
DROPPABLE_EXTS = IMAGE_DROP_EXTS | FILE_DROP_EXTS

ROOT_DIR = Path(__file__).resolve().parent
LOGO_CANDIDATES = (
    ROOT_DIR / "frontend" / "public" / "logo.png",
    ROOT_DIR / "assests" / "images (19).jfif",
    ROOT_DIR / "assests" / "peter_pool.ico",
)


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _load_font(size_px: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\seguisb.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\seguisb.ttf", r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size_px)
            except Exception:
                pass
    return ImageFont.load_default()


_LOGO_CACHE: dict[int, Image.Image] = {}


def _load_circular_logo(diameter: int) -> Image.Image:
    cached = _LOGO_CACHE.get(diameter)
    if cached is not None:
        return cached
    for path in LOGO_CANDIDATES:
        if path.is_file():
            try:
                src = Image.open(path).convert("RGBA").resize((diameter, diameter), Image.Resampling.LANCZOS)
                mask = Image.new("L", (diameter, diameter), 0)
                inset = max(1, diameter // 16)
                ImageDraw.Draw(mask).ellipse((inset, inset, diameter - 1 - inset, diameter - 1 - inset), fill=255)
                out = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 0))
                out.paste(src, (0, 0), mask)
                _LOGO_CACHE[diameter] = out
                return out
            except Exception:
                pass
    fallback = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 0))
    ImageDraw.Draw(fallback).ellipse((0, 0, diameter - 1, diameter - 1), fill=(220, 38, 38, 255))
    _LOGO_CACHE[diameter] = fallback
    return fallback


def _pil_rgba_to_premultiplied_bgra(img: Image.Image) -> bytes:
    """Convert RGBA Pillow image to top-down premultiplied BGRA bytes in native C."""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    r, g, b, a = img.split()
    return Image.merge(
        "RGBA",
        (
            ImageChops.multiply(b, a),
            ImageChops.multiply(g, a),
            ImageChops.multiply(r, a),
            a,
        ),
    ).tobytes()


def _draw_mic_icon(
    canvas: Image.Image,
    cx: int,
    cy: int,
    size_px: int,
    color: tuple[int, int, int, int],
    slashed: bool,
    scale_mul: float = 1.0,
    rotate_deg: float = 0.0,
) -> None:
    """Draw the Uiverse catraco mic / mic-slash icon with optional keyframes-fill transform."""
    box = max(8, int(round(size_px * 1.6)))
    layer = Image.new("RGBA", (box, box), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    mid = box // 2
    s = size_px * 0.42

    # Microphone capsule body
    cap_w = max(2, int(round(s * 0.56)))
    cap_h = max(4, int(round(s * 1.08)))
    d.rounded_rectangle(
        (mid - cap_w, mid - cap_h, mid + cap_w, mid + int(round(s * 0.25))),
        radius=cap_w,
        fill=color,
    )

    # Outer U-stand arc + vertical stem + base
    lw = max(1, int(round(s * 0.24)))
    arc_r = max(3, int(round(s * 0.96)))
    d.arc(
        (mid - arc_r, mid - int(round(s * 0.55)), mid + arc_r, mid + arc_r),
        start=0,
        end=180,
        fill=color,
        width=lw,
    )
    stem_top = mid + arc_r - max(1, lw // 2)
    stem_bot = mid + int(round(s * 1.32))
    d.line((mid, stem_top, mid, stem_bot), fill=color, width=lw)
    base_w = max(3, int(round(s * 0.65)))
    d.line((mid - base_w, stem_bot, mid + base_w, stem_bot), fill=color, width=lw)

    if slashed:
        # Clean diagonal slash matching FontAwesome microphone-slash
        pad = int(round(s * 1.15))
        d.line((mid - pad, mid - pad, mid + pad, mid + pad), fill=(0, 0, 0, 255), width=lw + 2)
        d.line((mid - pad, mid - pad, mid + pad, mid + pad), fill=color, width=lw)

    if abs(scale_mul - 1.0) > 0.01 or abs(rotate_deg) > 0.1:
        nw = max(4, int(round(box * scale_mul)))
        nh = max(4, int(round(box * scale_mul)))
        layer = layer.resize((nw, nh), Image.Resampling.LANCZOS)
        if abs(rotate_deg) > 0.1:
            layer = layer.rotate(rotate_deg, resample=Image.Resampling.BICUBIC, expand=True)

    lx = cx - layer.width // 2
    ly = cy - layer.height // 2
    canvas.alpha_composite(layer, (lx, ly))


class NativeDynamicIsland:
    """Floating Win32 per-pixel alpha Dynamic Island pill + transparent output bubble."""

    LOGICAL_H = 44
    BUBBLE_MAX_W = 340
    VISIBLE_LINES = 6

    def __init__(
        self,
        on_new_chat: Callable[[], None] | None = None,
        on_voice: Callable[[], None] | None = None,
        on_overlay: Callable[[], None] | None = None,
        on_close: Callable[[], None] | None = None,
        on_wake_toggle: Callable[[], None] | None = None,
        on_file_drop: Callable[[str], None] | None = None,
        wake_enabled: bool = False,
    ) -> None:
        self.on_new_chat = on_new_chat
        self.on_voice = on_voice
        self.on_overlay = on_overlay
        self.on_close = on_close
        self.on_wake_toggle = on_wake_toggle
        self.on_file_drop = on_file_drop

        self.hwnd: int = 0
        self.visible: bool = False
        self.compact: bool = False
        self.recording: bool = False
        self.running_task: bool = False
        self.wake_enabled: bool = bool(wake_enabled)
        self.status_text: str = ""
        self._hover_id: str | None = None
        self._tracking_leave: bool = False
        self._hit_boxes: dict[str, tuple[int, int, int, int]] = {}
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None

        # Short keyframes-fill toggle animation state for Mic button + Punch-Hole morph
        self._mic_anim_t: float = 1.0
        self._mic_anim_lock = threading.Lock()
        self._compact_t: float = 0.0
        self._compact_anim_lock = threading.Lock()
        self._compact_gen: int = 0
        self._morphing_compact: bool = False
        self._paint_lock = threading.Lock()
        self._window_alpha: int = 255
        self._show_gen: int = 0
        self._proc_angle: int = 0
        self._proc_gen: int = 0
        self._proc_lock = threading.Lock()
        self._scroll_line: int = 0
        self._max_scroll: int = 0

        # Drag / click disambiguation state
        self._drag_active: bool = False
        self._drag_moved: bool = False
        self._drag_hit: str | None = None
        self._drag_cursor0: tuple[int, int] = (0, 0)
        self._drag_win0: tuple[int, int] = (0, 0)

        self._scale = self._detect_scale()
        self._pos_x: int | None = None
        self._pos_y: int = int(round(12 * self._scale))
        self._anchor_left: int | None = None
        self._punch_pos: tuple[int, int] | None = None
        self._pill_x0_phys: int = 0
        self.pw: int = int(round(270 * self._scale))
        self.ph: int = int(round(self.LOGICAL_H * self._scale))
        self._pill_w: int = self.pw

    def _detect_scale(self) -> float:
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
            return (dpi / 96.0) if dpi else 1.0
        except Exception:
            return 1.0

    def _screen_width(self) -> int:
        try:
            return int(ctypes.windll.user32.GetSystemMetrics(0))
        except Exception:
            return 1920

    def start(self, initially_visible: bool = True) -> None:
        if self._thread is not None and self._thread.is_alive():
            if initially_visible:
                self.show()
            return
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(initially_visible,),
            name="peter-pool-island",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass

    def show(self, animate: bool = True) -> None:
        self.visible = True
        if not self.hwnd:
            return
        if not animate:
            self._window_alpha = 255
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_USER + 50, 1, 0)
            except Exception:
                pass
            return

        self._show_gen += 1
        gen = self._show_gen
        self._window_alpha = 110
        try:
            win32gui.PostMessage(self.hwnd, win32con.WM_USER + 50, 1, 0)
        except Exception:
            return

        def _fade_in() -> None:
            for a in (175, 225, 255):
                time.sleep(0.018)
                if gen != self._show_gen or not self.visible or not self.hwnd:
                    return
                self._window_alpha = a
                try:
                    win32gui.PostMessage(self.hwnd, win32con.WM_USER + 51, 0, 0)
                except Exception:
                    break

        threading.Thread(target=_fade_in, daemon=True).start()

    def hide(self) -> None:
        self._show_gen += 1
        self.visible = False
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_USER + 50, 0, 0)
            except Exception:
                pass

    def clear_output(self) -> None:
        self.set_state(status_text="")

    def set_compact(self, compact: bool, animate: bool = True) -> None:
        """Toggle between full Dynamic Island Pill (False) and circular Punch-Hole logo (True)."""
        if compact == self.compact:
            return
        self.compact = compact
        if compact:
            if self._punch_pos is not None:
                self._anchor_left, self._pos_y = self._punch_pos
        else:
            if self._anchor_left is not None:
                self._punch_pos = (self._anchor_left, self._pos_y)

        target = 1.0 if compact else 0.0
        if not animate or not self.hwnd:
            with self._compact_anim_lock:
                self._compact_gen += 1
                self._compact_t = target
                self._morphing_compact = False
            if self.hwnd:
                try:
                    win32gui.PostMessage(self.hwnd, win32con.WM_USER + 51, 0, 0)
                except Exception:
                    pass
            return

        with self._compact_anim_lock:
            self._compact_gen += 1
            gen = self._compact_gen
            start_t = self._compact_t
            self._morphing_compact = True

        def _morph() -> None:
            steps = 9
            try:
                for idx in range(1, steps + 1):
                    u = idx / steps
                    # Smooth cubic ease-out for silky Pill <-> Punch-Hole transition
                    frac = 1.0 - (1.0 - u) ** 3
                    with self._compact_anim_lock:
                        if gen != self._compact_gen:
                            return
                        self._compact_t = start_t + (target - start_t) * frac
                    if self.hwnd:
                        try:
                            win32gui.PostMessage(self.hwnd, win32con.WM_USER + 51, 0, 0)
                        except Exception:
                            break
                    time.sleep(0.014)
            finally:
                with self._compact_anim_lock:
                    if gen == self._compact_gen:
                        self._morphing_compact = False

        threading.Thread(target=_morph, daemon=True).start()

    def toggle_compact(self) -> None:
        self.set_compact(not self.compact, animate=True)

    def set_state(
        self,
        *,
        recording: bool | None = None,
        running: bool | None = None,
        status_text: str | None = None,
        wake_enabled: bool | None = None,
    ) -> None:
        changed = False
        mic_toggled = False
        if wake_enabled is not None and bool(wake_enabled) != self.wake_enabled:
            self.wake_enabled = bool(wake_enabled)
            changed = True
        if recording is not None and recording != self.recording:
            self.recording = recording
            changed = True
            mic_toggled = True
        started_proc = False
        stopped_proc = False
        if running is not None and running != self.running_task:
            self.running_task = running
            changed = True
            if running:
                started_proc = True
            else:
                stopped_proc = True
        if status_text is not None and status_text != self.status_text:
            self.status_text = status_text.strip()
            if not self.running_task:
                self._scroll_line = 0
            changed = True

        if stopped_proc:
            with self._proc_lock:
                self._proc_gen += 1
        if started_proc:
            self._trigger_processing_loop()

        if mic_toggled:
            self._trigger_mic_keyframes()
        elif changed and self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_USER + 51, 0, 0)
            except Exception:
                pass

    def _trigger_processing_loop(self) -> None:
        """Drive a smooth ~33 FPS mint arc spinner around the Punch-Hole / Logo while running."""
        if not self.hwnd:
            return
        with self._proc_lock:
            self._proc_gen += 1
            gen = self._proc_gen

        def _spin() -> None:
            while self.running_task:
                with self._proc_lock:
                    if gen != self._proc_gen or not self.running_task:
                        return
                    self._proc_angle = (self._proc_angle + 11) % 360
                if self.hwnd:
                    try:
                        win32gui.PostMessage(self.hwnd, win32con.WM_USER + 51, 0, 0)
                    except Exception:
                        break
                time.sleep(0.03)

        threading.Thread(target=_spin, daemon=True).start()

    def _trigger_mic_keyframes(self) -> None:
        """Play the 0.45s Uiverse keyframes-fill bounce (0 -> -10deg 1.2x -> 1.0x) on toggle."""
        if not self.hwnd:
            return

        def animate() -> None:
            steps = (0.25, 0.55, 0.85, 1.0)
            for t in steps:
                with self._mic_anim_lock:
                    self._mic_anim_t = t
                if self.hwnd:
                    try:
                        win32gui.PostMessage(self.hwnd, win32con.WM_USER + 51, 0, 0)
                    except Exception:
                        break
                time.sleep(0.085)

        threading.Thread(target=animate, daemon=True).start()

    def _mic_transform(self) -> tuple[float, float]:
        with self._mic_anim_lock:
            t = self._mic_anim_t
        if t >= 0.99:
            return 1.0, 0.0
        # 0 -> 0.5 ramps scale 0..1.2 & tilt -10deg; 0.5 -> 1.0 settles back to 1.0, 0deg
        if t <= 0.5:
            p = t / 0.5
            return max(0.2, 1.2 * p), 10.0 * p
        p = (t - 0.5) / 0.5
        return 1.2 - 0.2 * p, 10.0 * (1.0 - p)

    def _render_bitmap(self) -> tuple[bytes, int, int, int, int]:
        ss = 2
        s = self._scale * ss
        pill_h = int(round(self.LOGICAL_H * s))
        pad_x = int(round(9 * s))
        logo_d = int(round(28 * s))
        gap = int(round(6 * s))
        btn_h = int(round(26 * s))
        btn_r = btn_h // 2
        close_d = int(round(22 * s))

        font = _load_font(int(round(11.5 * s)), bold=False)
        probe_img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        d_probe = ImageDraw.Draw(probe_img)

        pad_btn_x = int(round(11 * s))
        use_wake_btn = self.on_wake_toggle is not None
        first_label = "Hey Peter" if use_wake_btn else "New Chat"
        dot_extra = int(round(11 * s)) if use_wake_btn else 0
        first_btn_w = (
            d_probe.textbbox((0, 0), first_label, font=font)[2]
            - d_probe.textbbox((0, 0), first_label, font=font)[0]
        ) + pad_btn_x * 2 + dot_extra
        mic_btn_w = int(round(32 * s)) if not self.running_task else int(round(56 * s))
        overlay_w = (d_probe.textbbox((0, 0), "Overlay", font=font)[2] - d_probe.textbbox((0, 0), "Overlay", font=font)[0]) + pad_btn_x * 2

        # Exact compact pill width — zero leftover gap between Overlay and Close (x)
        full_pill_w = (
            pad_x
            + logo_d
            + int(round(7 * s))
            + first_btn_w
            + gap
            + mic_btn_w
            + gap
            + overlay_w
            + int(round(7 * s))
            + close_d
            + pad_x
        )

        with self._compact_anim_lock:
            c_t = self._compact_t
        punch_d = pill_h
        pill_w = int(round(full_pill_w + (punch_d - full_pill_w) * c_t))

        # Optional SkyDive-style transparent scrollable output card below pill / punch-hole
        bubble_w = 0
        bubble_h = 0
        gap_y = int(round(8 * s))
        out_font = _load_font(int(round(12 * s)), bold=False)
        wrapped_lines: list[str] = []
        total_lines = 0
        if self.status_text:
            bubble_w = max(pill_w, int(round(self.BUBBLE_MAX_W * s)))
            max_chars = 41
            raw_lines: list[str] = []
            for para in self.status_text.splitlines():
                raw_lines.extend(textwrap.wrap(para, width=max_chars) or [""])
            total_lines = len(raw_lines)
            self._max_scroll = max(0, total_lines - self.VISIBLE_LINES)
            if self.running_task:
                self._scroll_line = self._max_scroll
            else:
                self._scroll_line = max(0, min(self._scroll_line, self._max_scroll))
            wrapped_lines = raw_lines[self._scroll_line : self._scroll_line + self.VISIBLE_LINES]
            line_h = int(round(16.5 * s))
            bubble_pad_y = int(round(10 * s))
            bubble_h = bubble_pad_y * 2 + max(1, len(wrapped_lines)) * line_h
        else:
            self._max_scroll = 0
            self._scroll_line = 0

        total_w = max(pill_w, bubble_w)
        total_h = pill_h + ((gap_y + bubble_h) if bubble_h > 0 else 0)
        pill_x0 = (total_w - pill_w) // 2

        canvas = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
        d = ImageDraw.Draw(canvas)

        # Borderless pure black capsule or circular Punch-Hole (melts into desktop)
        is_punch = c_t >= 0.85
        outline_col = None
        if self.recording:
            outline_col = (239, 68, 68, 220)
        elif is_punch and self.status_text and not self.running_task:
            outline_col = (52, 211, 153, 190)
        elif is_punch and self.wake_enabled and not self.running_task:
            outline_col = (74, 222, 128, 150)

        d.rounded_rectangle(
            (pill_x0, 0, pill_x0 + pill_w - 1, pill_h - 1),
            radius=pill_h // 2,
            fill=(0, 0, 0, 255),
            outline=outline_col,
            width=max(1, ss) if outline_col else 0,
        )

        # Circular Peter Pool logo continuously interpolated for zero-pop Punch-Hole morph
        logo_draw_d = max(12, int(round(logo_d + 4 * s * c_t)))
        logo_x_expanded = pill_x0 + pad_x
        logo_x_punch = pill_x0 + (pill_w - logo_draw_d) // 2
        logo_x = int(round(logo_x_expanded + (logo_x_punch - logo_x_expanded) * c_t))
        logo_y = (pill_h - logo_draw_d) // 2

        hit_boxes: dict[str, tuple[int, int, int, int]] = {}
        if is_punch:
            hit_boxes["logo"] = (pill_x0 // ss, 0, (pill_x0 + pill_w) // ss, pill_h // ss)
        else:
            hit_pad = int(round(3 * s))
            hit_boxes["logo"] = (
                max(0, (logo_x - hit_pad) // ss),
                0,
                (logo_x + logo_draw_d + hit_pad) // ss,
                pill_h // ss,
            )

        if c_t < 0.42:
            btn_layer = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
            bd = ImageDraw.Draw(btn_layer)
            cursor_x = logo_x + logo_draw_d + int(round(7 * s))
            btn_y = (pill_h - btn_h) // 2
            fade_a = max(0.0, min(1.0, 1.0 - (c_t / 0.42)))

            # Button 1: Hey Peter wake toggle (or fallback New Chat)
            nc_hover = self._hover_id in ("wake", "new_chat")
            wake_active = use_wake_btn and self.wake_enabled
            bd.rounded_rectangle(
                (cursor_x, btn_y, cursor_x + first_btn_w, btn_y + btn_h),
                radius=btn_r,
                fill=(16, 46, 28, 255)
                if wake_active
                else ((30, 30, 35, 255) if nc_hover else (16, 16, 19, 255)),
                outline=(74, 222, 128, 210)
                if wake_active
                else ((68, 68, 76, 255) if nc_hover else (44, 44, 50, 255)),
                width=max(1, ss),
            )
            nb = bd.textbbox((0, 0), first_label, font=font)
            text_w = nb[2] - nb[0]
            btn_cy = btn_y + btn_h / 2.0
            ty_center = int(round(btn_cy - (nb[1] + nb[3]) / 2.0))
            if use_wake_btn:
                dot_d = max(4, int(round(5.5 * s)))
                dot_gap = int(round(6 * s))
                group_w = dot_d + dot_gap + text_w
                group_x = cursor_x + (first_btn_w - group_w) / 2.0
                dot_x = int(round(group_x))
                dot_y = int(round(btn_cy - dot_d / 2.0))
                bd.ellipse(
                    (dot_x, dot_y, dot_x + dot_d, dot_y + dot_d),
                    fill=(74, 222, 128, 255) if wake_active else (113, 113, 122, 255),
                )
                text_cx = group_x + dot_d + dot_gap + text_w / 2.0
                tx_center = int(round(text_cx - (nb[0] + nb[2]) / 2.0))
            else:
                tx_center = int(round(cursor_x + first_btn_w / 2.0 - (nb[0] + nb[2]) / 2.0))
            bd.text(
                (tx_center, ty_center),
                first_label,
                font=font,
                fill=(187, 247, 208, 255) if wake_active else (245, 245, 248, 255),
            )
            if c_t < 0.15:
                hit_key = "wake" if use_wake_btn else "new_chat"
                hit_boxes[hit_key] = (cursor_x // ss, btn_y // ss, (cursor_x + first_btn_w) // ss, (btn_y + btn_h) // ss)
            cursor_x += first_btn_w + gap

            # Button 2: Uiverse Mic toggle / Stop button
            mic_hover = self._hover_id == "voice"
            is_alert = self.recording or self.running_task
            bd.rounded_rectangle(
                (cursor_x, btn_y, cursor_x + mic_btn_w, btn_y + btn_h),
                radius=btn_r,
                fill=(195, 34, 34, 255) if is_alert else ((30, 30, 35, 255) if mic_hover else (16, 16, 19, 255)),
                outline=(239, 68, 68, 255) if is_alert else ((68, 68, 76, 255) if mic_hover else (44, 44, 50, 255)),
                width=max(1, ss),
            )
            if self.running_task:
                sb = bd.textbbox((0, 0), "Stop", font=font)
                bd.text(
                    (
                        int(round(cursor_x + mic_btn_w / 2.0 - (sb[0] + sb[2]) / 2.0)),
                        int(round(btn_y + btn_h / 2.0 - (sb[1] + sb[3]) / 2.0)),
                    ),
                    "Stop",
                    font=font,
                    fill=(255, 255, 255, 255),
                )
            else:
                scale_mul, rot_deg = self._mic_transform()
                mic_col = (255, 255, 255, 255) if (self.recording or mic_hover) else (165, 165, 176, 255)
                _draw_mic_icon(
                    btn_layer,
                    cursor_x + mic_btn_w // 2,
                    btn_y + btn_h // 2,
                    int(round(14 * s)),
                    color=mic_col,
                    slashed=self.recording,
                    scale_mul=scale_mul,
                    rotate_deg=rot_deg,
                )
                bd = ImageDraw.Draw(btn_layer)
            if c_t < 0.15:
                hit_boxes["voice"] = (cursor_x // ss, btn_y // ss, (cursor_x + mic_btn_w) // ss, (btn_y + btn_h) // ss)
            cursor_x += mic_btn_w + gap

            # Button 3: Overlay (flat dark pill)
            ov_hover = self._hover_id == "overlay"
            bd.rounded_rectangle(
                (cursor_x, btn_y, cursor_x + overlay_w, btn_y + btn_h),
                radius=btn_r,
                fill=(30, 30, 35, 255) if ov_hover else (16, 16, 19, 255),
                outline=(68, 68, 76, 255) if ov_hover else (44, 44, 50, 255),
                width=max(1, ss),
            )
            ob = bd.textbbox((0, 0), "Overlay", font=font)
            bd.text(
                (
                    int(round(cursor_x + overlay_w / 2.0 - (ob[0] + ob[2]) / 2.0)),
                    int(round(btn_y + btn_h / 2.0 - (ob[1] + ob[3]) / 2.0)),
                ),
                "Overlay",
                font=font,
                fill=(245, 245, 248, 255),
            )
            if c_t < 0.15:
                hit_boxes["overlay"] = (cursor_x // ss, btn_y // ss, (cursor_x + overlay_w) // ss, (btn_y + btn_h) // ss)
            cursor_x += overlay_w + int(round(7 * s))

            # Compact Close (x) tightly placed right after Overlay
            close_x = cursor_x
            close_y = (pill_h - close_d) // 2
            if self._hover_id == "close":
                bd.ellipse((close_x, close_y, close_x + close_d, close_y + close_d), fill=(36, 36, 40, 255))
            cx_m = close_x + close_d // 2
            cy_m = close_y + close_d // 2
            arm = int(round(3.5 * s))
            x_col = (245, 245, 248, 255) if self._hover_id == "close" else (155, 155, 165, 240)
            lw = max(1, int(round(1.4 * s)))
            bd.line((cx_m - arm, cy_m - arm, cx_m + arm, cy_m + arm), fill=x_col, width=lw)
            bd.line((cx_m - arm, cy_m + arm, cx_m + arm, cy_m - arm), fill=x_col, width=lw)
            if c_t < 0.15:
                hit_boxes["close"] = (close_x // ss, close_y // ss, (close_x + close_d) // ss, (close_y + close_d) // ss)

            # Clip buttons cleanly inside shrinking capsule & apply smooth fade
            cap_mask = Image.new("L", (total_w, total_h), 0)
            ImageDraw.Draw(cap_mask).rounded_rectangle(
                (pill_x0 + 1, 1, pill_x0 + pill_w - 2, pill_h - 2),
                radius=max(1, (pill_h // 2) - 1),
                fill=int(round(255 * fade_a)),
            )
            br, bg, bb, ba = btn_layer.split()
            ba = ImageChops.multiply(ba, cap_mask)
            btn_layer = Image.merge("RGBA", (br, bg, bb, ba))
            canvas.alpha_composite(btn_layer, (0, 0))
            d = ImageDraw.Draw(canvas)

        # Draw logo + processing spinner AFTER button fade so logo stays crisp on top
        canvas.alpha_composite(_load_circular_logo(logo_draw_d), (logo_x, logo_y))
        if self.running_task:
            with self._proc_lock:
                ang = self._proc_angle
            arc_pad = max(2, int(round(1.5 * s)))
            arc_box = (
                pill_x0 + arc_pad if is_punch else logo_x - arc_pad,
                arc_pad if is_punch else logo_y - arc_pad,
                pill_x0 + pill_w - 1 - arc_pad if is_punch else logo_x + logo_draw_d + arc_pad,
                pill_h - 1 - arc_pad if is_punch else logo_y + logo_draw_d + arc_pad,
            )
            arc_w = max(2, int(round(2.0 * s)))
            d.arc(arc_box, start=ang, end=ang + 115, fill=(74, 222, 128, 255), width=arc_w)
            d.arc(arc_box, start=ang + 180, end=ang + 235, fill=(74, 222, 128, 120), width=arc_w)

        # SkyDive-style transparent floating output card directly below the pill
        if bubble_h > 0:
            bx0 = (total_w - bubble_w) // 2
            by0 = pill_h + gap_y
            bx1 = bx0 + bubble_w - 1
            by1 = by0 + bubble_h - 1
            d.rounded_rectangle(
                (bx0, by0, bx1, by1),
                radius=int(round(14 * s)),
                fill=(4, 4, 6, 242),
                outline=None,
                width=0,
            )
            tx0 = bx0 + int(round(14 * s))
            ty0 = by0 + int(round(10 * s))
            line_h = int(round(16.5 * s))
            for idx, line in enumerate(wrapped_lines):
                d.text((tx0, ty0 + idx * line_h), line, font=out_font, fill=(240, 240, 245, 255))

            # Subtle scrollbar indicator when output overflows visible lines
            if total_lines > self.VISIBLE_LINES:
                sb_x = bx1 - int(round(5 * s))
                sb_top = by0 + int(round(24 * s))
                sb_bot = by1 - int(round(10 * s))
                if sb_bot > sb_top + 6:
                    track_h = sb_bot - sb_top
                    d.rounded_rectangle(
                        (sb_x - max(1, ss // 2), sb_top, sb_x + max(1, ss // 2), sb_bot),
                        radius=max(1, ss),
                        fill=(255, 255, 255, 28),
                    )
                    thumb_h = max(int(round(12 * s)), int(round(track_h * (self.VISIBLE_LINES / total_lines))))
                    ratio = self._scroll_line / max(1, self._max_scroll)
                    thumb_y = sb_top + int(round((track_h - thumb_h) * ratio))
                    d.rounded_rectangle(
                        (sb_x - max(1, ss // 2), thumb_y, sb_x + max(1, ss // 2), thumb_y + thumb_h),
                        radius=max(1, ss),
                        fill=(180, 180, 195, 165),
                    )

            # Subtle dismiss (x) on output bubble
            lw = max(1, int(round(1.4 * s)))
            dx_c = bx1 - int(round(16 * s))
            dy_c = by0 + int(round(14 * s))
            d_arm = int(round(3.2 * s))
            d_col = (255, 255, 255, 255) if self._hover_id == "dismiss_output" else (140, 140, 150, 220)
            d.line((dx_c - d_arm, dy_c - d_arm, dx_c + d_arm, dy_c + d_arm), fill=d_col, width=lw)
            d.line((dx_c - d_arm, dy_c + d_arm, dx_c + d_arm, dy_c - d_arm), fill=d_col, width=lw)
            d_pad = int(round(10 * s))
            hit_boxes["dismiss_output"] = (
                (dx_c - d_pad) // ss,
                (dy_c - d_pad) // ss,
                (dx_c + d_pad) // ss,
                (dy_c + d_pad) // ss,
            )

        self._hit_boxes = hit_boxes
        phys_w = total_w // ss
        phys_h = total_h // ss
        downsampled = canvas.resize((phys_w, phys_h), Image.Resampling.LANCZOS)
        return _pil_rgba_to_premultiplied_bgra(downsampled), phys_w, phys_h, pill_w // ss, pill_h // ss, pill_x0 // ss

    def _paint(self) -> None:
        if not self.hwnd:
            return
        with self._paint_lock:
            bgra, new_w, new_h, pill_w_phys, _pill_h, pill_x0_phys = self._render_bitmap()
            sw = self._screen_width()
            self._pill_x0_phys = pill_x0_phys

            if self._pos_x is None:
                self._pos_x = max(0, (sw - new_w) // 2)
                self._anchor_left = self._pos_x + pill_x0_phys
            elif not self._drag_active and self._anchor_left is not None:
                clamped_pill_left = max(0, min(self._anchor_left, max(0, sw - pill_w_phys)))
                self._pos_x = max(0, min(clamped_pill_left - pill_x0_phys, max(0, sw - new_w)))
            self.pw, self.ph = new_w, new_h

            bmi = _BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.biWidth = self.pw
            bmi.biHeight = -self.ph
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0

            screen_dc = ctypes.windll.user32.GetDC(0)
            mem_dc = ctypes.windll.gdi32.CreateCompatibleDC(screen_dc)
            bits_ptr = ctypes.c_void_p()
            dib = ctypes.windll.gdi32.CreateDIBSection(
                mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0
            )
            old_bmp = ctypes.windll.gdi32.SelectObject(mem_dc, dib)
            ctypes.memmove(bits_ptr, bgra, len(bgra))

            pt_dst = wintypes.POINT(self._pos_x, self._pos_y)
            sz = wintypes.SIZE(self.pw, self.ph)
            pt_src = wintypes.POINT(0, 0)
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, self._window_alpha)), AC_SRC_ALPHA)

            ctypes.windll.user32.UpdateLayeredWindow(
                self.hwnd,
                screen_dc,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                mem_dc,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )

            ctypes.windll.gdi32.SelectObject(mem_dc, old_bmp)
            ctypes.windll.gdi32.DeleteObject(dib)
            ctypes.windll.gdi32.DeleteDC(mem_dc)
            ctypes.windll.user32.ReleaseDC(0, screen_dc)

    def _hit_test(self, x: int, y: int) -> str | None:
        for btn_id, (x0, y0, x1, y1) in self._hit_boxes.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return btn_id
        return None

    def _trigger(self, btn_id: str) -> None:
        if btn_id == "logo":
            self.toggle_compact()
            return
        if btn_id == "dismiss_output":
            self.clear_output()
            return
        fn_map = {
            "wake": self.on_wake_toggle,
            "new_chat": self.on_new_chat,
            "voice": self.on_voice,
            "overlay": self.on_overlay,
            "close": self.on_close,
        }
        cb = fn_map.get(btn_id)
        if cb:
            threading.Thread(target=cb, daemon=True).start()

    def _run_loop(self, initially_visible: bool) -> None:
        wc = win32gui.WNDCLASS()
        hinst = wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = "PeterPoolDynamicIsland"
        wc.lpfnWndProc = self._wnd_proc
        wc.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
        try:
            class_atom = win32gui.RegisterClass(wc)
        except win32gui.error:
            class_atom = "PeterPoolDynamicIsland"

        ex_style = (
            win32con.WS_EX_LAYERED
            | win32con.WS_EX_TOPMOST
            | win32con.WS_EX_TOOLWINDOW
        )
        self.hwnd = win32gui.CreateWindowEx(
            ex_style,
            class_atom,
            "Peter Pool Island",
            win32con.WS_POPUP,
            0,
            self._pos_y,
            self.pw,
            self.ph,
            0,
            0,
            hinst,
            None,
        )
        try:
            shell32 = ctypes.windll.shell32
            shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
            shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
            shell32.DragQueryFileW.restype = wintypes.UINT
            shell32.DragFinish.argtypes = [ctypes.c_void_p]
            shell32.DragAcceptFiles(self.hwnd, True)
        except Exception:
            pass
        self._paint()
        if initially_visible:
            self.visible = True
            win32gui.SetWindowPos(
                self.hwnd,
                win32con.HWND_TOPMOST,
                self._pos_x or 0,
                self._pos_y,
                self.pw,
                self.ph,
                win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
            )
        self._ready.set()
        win32gui.PumpMessages()

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == win32con.WM_USER + 50:
            if wparam:
                self._paint()
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
                )
            else:
                win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
            return 0

        if msg == win32con.WM_USER + 51:
            self._paint()
            return 0

        if msg == win32con.WM_MOVE:
            if not self._morphing_compact:
                r = win32gui.GetWindowRect(hwnd)
                self._pos_x = r[0]
                self._pos_y = r[1]
            return 0

        if msg == win32con.WM_MOUSEMOVE:
            if self._drag_active:
                cx, cy = win32gui.GetCursorPos()
                dx = cx - self._drag_cursor0[0]
                dy = cy - self._drag_cursor0[1]
                if not self._drag_moved and (abs(dx) > 4 or abs(dy) > 4):
                    self._drag_moved = True
                if self._drag_moved:
                    nx = self._drag_win0[0] + dx
                    ny = max(0, self._drag_win0[1] + dy)
                    self._pos_x = nx
                    self._pos_y = ny
                    self._anchor_left = nx + self._pill_x0_phys
                    self._punch_pos = (self._anchor_left, ny) if self.compact else None
                    win32gui.SetWindowPos(
                        hwnd,
                        win32con.HWND_TOPMOST,
                        nx,
                        ny,
                        0,
                        0,
                        win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
                    )
                return 0

            if not self._tracking_leave:
                tme = (ctypes.c_uint32 * 4)(16, TME_LEAVE, hwnd, 0)
                ctypes.windll.user32.TrackMouseEvent(ctypes.byref(tme))
                self._tracking_leave = True
            lx = ctypes.c_int16(lparam & 0xFFFF).value
            ly = ctypes.c_int16((lparam >> 16) & 0xFFFF).value
            hit = self._hit_test(lx, ly)
            if hit != self._hover_id:
                self._hover_id = hit
                self._paint()
            return 0

        if msg == WM_MOUSELEAVE:
            self._tracking_leave = False
            if self._hover_id is not None:
                self._hover_id = None
                self._paint()
            return 0

        if msg == win32con.WM_LBUTTONDOWN:
            lx = ctypes.c_int16(lparam & 0xFFFF).value
            ly = ctypes.c_int16((lparam >> 16) & 0xFFFF).value
            hit = self._hit_test(lx, ly)
            self._drag_active = True
            self._drag_moved = False
            self._drag_hit = hit
            self._drag_cursor0 = win32gui.GetCursorPos()
            self._drag_win0 = (self._pos_x or 0, self._pos_y)
            win32gui.SetCapture(hwnd)
            return 0

        if msg == win32con.WM_LBUTTONUP:
            if self._drag_active:
                moved = self._drag_moved
                hit = self._drag_hit
                self._drag_active = False
                self._drag_moved = False
                self._drag_hit = None
                try:
                    win32gui.ReleaseCapture()
                except Exception:
                    pass
                if not moved and hit is not None:
                    self._trigger(hit)
            return 0

        if msg == win32con.WM_RBUTTONUP:
            # Right-clicking Punch-Hole or Island toggles Hey Peter wake word directly
            if self.on_wake_toggle is not None:
                threading.Thread(target=self.on_wake_toggle, daemon=True).start()
            return 0

        if msg == win32con.WM_CAPTURECHANGED:
            self._drag_active = False
            self._drag_moved = False
            self._drag_hit = None
            return 0

        if msg == win32con.WM_MOUSEWHEEL:
            if self._max_scroll > 0:
                delta = ctypes.c_int16((wparam >> 16) & 0xFFFF).value
                step = -2 if delta > 0 else 2
                next_scroll = max(0, min(self._scroll_line + step, self._max_scroll))
                if next_scroll != self._scroll_line:
                    self._scroll_line = next_scroll
                    self._paint()
            return 0

        if msg == WM_DROPFILES:
            self._handle_drop_files(wparam)
            return 0

        if msg == win32con.WM_CLOSE:
            win32gui.DestroyWindow(hwnd)
            return 0

        if msg == win32con.WM_DESTROY:
            self.hwnd = 0
            win32gui.PostQuitMessage(0)
            return 0

        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _handle_drop_files(self, hdrop: int) -> None:
        """Accept dragged image files onto the Dynamic Island or Punch Hole for instant OCR."""
        paths: list[str] = []
        try:
            shell32 = ctypes.windll.shell32
            hdrop_ptr = ctypes.c_void_p(hdrop)
            count = shell32.DragQueryFileW(hdrop_ptr, 0xFFFFFFFF, None, 0)
            for idx in range(count):
                length = shell32.DragQueryFileW(hdrop_ptr, idx, None, 0)
                if length <= 0:
                    continue
                buf = ctypes.create_unicode_buffer(length + 2)
                shell32.DragQueryFileW(hdrop_ptr, idx, buf, length + 2)
                if buf.value:
                    paths.append(buf.value)
            shell32.DragFinish(hdrop_ptr)
        except Exception:
            pass

        if not paths:
            return
        drop_path = next((p for p in paths if Path(p).suffix.lower() in DROPPABLE_EXTS), "")
        if not drop_path:
            self.set_state(running=False, status_text="Drop an image, code, or text/Office file to read it.")
            return
        if self.on_file_drop is not None:
            threading.Thread(target=self.on_file_drop, args=(drop_path,), daemon=True).start()
