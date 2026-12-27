"""Native Windows System Tray icon using win32gui.Shell_NotifyIcon."""

from __future__ import annotations

from pathlib import Path
import threading

import win32api
import win32con
import win32gui

ICON_PATH = Path(__file__).resolve().parent / "assests" / "peter_pool.ico"
WM_TRAYICON = win32con.WM_USER + 20
WM_WAKEUP_HUD = win32con.WM_USER + 30


class WindowsTrayIcon:
    """Native Windows System Tray icon with wake-word toggle & view-mode menu."""

    def __init__(
        self,
        on_island,
        on_overlay,
        on_console,
        on_quit,
        on_toggle_wake=None,
        get_wake_enabled=None,
    ) -> None:
        self.on_island = on_island
        self.on_overlay = on_overlay
        self.on_console = on_console
        self.on_quit = on_quit
        self.on_toggle_wake = on_toggle_wake
        self.get_wake_enabled = get_wake_enabled
        self.hwnd: int | None = None
        self._hicon: int = 0
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="peter-pool-tray", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        wc = win32gui.WNDCLASS()
        hinst = wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = "PeterPoolTrayWindow"
        wc.lpfnWndProc = self._wnd_proc
        try:
            class_atom = win32gui.RegisterClass(wc)
        except win32gui.error:
            class_atom = "PeterPoolTrayWindow"

        self.hwnd = win32gui.CreateWindow(
            class_atom,
            "PeterPoolTray",
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            hinst,
            None,
        )
        hicon = 0
        if ICON_PATH.is_file():
            try:
                hicon = win32gui.LoadImage(
                    0,
                    str(ICON_PATH),
                    win32con.IMAGE_ICON,
                    0,
                    0,
                    win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE,
                )
            except Exception:
                hicon = 0
        if not hicon:
            hicon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
        self._hicon = hicon

        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        nid = (self.hwnd, 0, flags, WM_TRAYICON, hicon, "Peter Pool — Ctrl+Shift+Space")
        win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, nid)
        win32gui.PumpMessages()

    def show_balloon(self, title: str, message: str) -> None:
        """Display a native System Tray balloon tip for reminders and alerts."""
        if not self.hwnd:
            return
        try:
            flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP | win32gui.NIF_INFO
            nid = (
                self.hwnd,
                0,
                flags,
                WM_TRAYICON,
                self._hicon,
                "Peter Pool — Ctrl+Shift+Space",
                message[:250],
                10,
                title[:60],
                win32gui.NIIF_INFO,
            )
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, nid)
        except Exception:
            pass

    def _show_menu(self) -> None:
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1001, "Show Black Dynamic Island")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1002, "Show Floating Overlay (Ctrl+Shift+Space)")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1003, "Open Full Console")
        if self.on_toggle_wake is not None:
            wake_on = bool(self.get_wake_enabled and self.get_wake_enabled())
            win32gui.AppendMenu(
                menu,
                win32con.MF_STRING,
                1005,
                f"Hands-Free Wake Word ('Hey Peter'): {'ON' if wake_on else 'OFF'}",
            )
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1004, "Quit Peter Pool")

        pos = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(self.hwnd)
        win32gui.TrackPopupMenu(
            menu,
            win32con.TPM_LEFTALIGN,
            pos[0],
            pos[1],
            0,
            self.hwnd,
            None,
        )
        win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_WAKEUP_HUD:
            self.on_island()
            return 0
        if msg == WM_TRAYICON:
            if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
                self.on_overlay()
            elif lparam == win32con.WM_RBUTTONUP:
                self._show_menu()
            return 0
        if msg == win32con.WM_COMMAND:
            cmd = win32api.LOWORD(wparam)
            if cmd == 1001:
                self.on_island()
            elif cmd == 1002:
                self.on_overlay()
            elif cmd == 1003:
                self.on_console()
            elif cmd == 1005 and self.on_toggle_wake is not None:
                self.on_toggle_wake()
            elif cmd == 1004:
                self.on_quit()
            return 0
        if msg == win32con.WM_DESTROY:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
            except Exception:
                pass
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
