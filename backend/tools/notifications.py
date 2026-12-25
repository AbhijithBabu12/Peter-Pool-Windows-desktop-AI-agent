from __future__ import annotations

import os
import subprocess
from typing import Any


_TOAST_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:AGENT_NOTIFY_TITLE)
$body = [System.Security.SecurityElement]::Escape($env:AGENT_NOTIFY_BODY)
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$title</text><text>$body</text></binding></visual></toast>")
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
"""


def send_windows_notification(title: str, message: str) -> dict[str, Any]:
    """Show a native Windows 11 toast notification safely without shell interpolation."""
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
        return {
            "delivered": result.returncode == 0,
            "error": result.stderr.strip() if result.returncode != 0 else "",
        }
    except Exception as exc:
        return {"delivered": False, "error": str(exc)}
