from __future__ import annotations

import os
import subprocess
import threading
from typing import Any

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows
    winreg = None  # type: ignore[assignment]

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows
    winsound = None  # type: ignore[assignment]


_TOAST_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:AGENT_NOTIFY_TITLE)
$body = [System.Security.SecurityElement]::Escape($env:AGENT_NOTIFY_BODY)
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast scenario='reminder'><visual><binding template='ToastGeneric'><text>$title</text><text>$body</text></binding></visual><audio src='ms-winsoundevent:Notification.Reminder'/></toast>")
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
"""


def is_windows_toast_enabled() -> bool:
    """Check whether Windows user toast notifications are enabled in the registry."""
    if winreg is None:
        return True
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\PushNotifications",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "ToastEnabled")
            return bool(int(val))
    except OSError:
        return True
    except Exception:
        return True


def play_reminder_chime() -> None:
    """Play a gentle non-blocking Windows system chime."""
    if winsound is None:
        return

    def _chime() -> None:
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass

    threading.Thread(target=_chime, daemon=True).start()


def send_windows_notification(title: str, message: str) -> dict[str, Any]:
    """Show a native Windows 11 reminder toast notification safely without shell interpolation."""
    toast_enabled = is_windows_toast_enabled()
    env = os.environ.copy()
    env["AGENT_NOTIFY_TITLE"] = title[:120]
    env["AGENT_NOTIFY_BODY"] = message[:300]

    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                _TOAST_PS_SCRIPT,
            ],
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        ok = result.returncode == 0
        if not ok or not toast_enabled:
            play_reminder_chime()
        return {
            "delivered": bool(ok and toast_enabled),
            "toast_enabled": toast_enabled,
            "error": (
                result.stderr.strip()
                if not ok
                else ("" if toast_enabled else "Windows Toast notifications are disabled (ToastEnabled=0).")
            ),
        }
    except Exception as exc:
        play_reminder_chime()
        return {"delivered": False, "toast_enabled": toast_enabled, "error": str(exc)}
