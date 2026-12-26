from __future__ import annotations

import json
import subprocess
from typing import Any


_READ_TOASTS_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.UI.Notifications.Management.UserNotificationListener, Windows.UI.Notifications.Management, ContentType=WindowsRuntime] | Out-Null
[Windows.UI.Notifications.NotificationKinds, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
$listener = [Windows.UI.Notifications.Management.UserNotificationListener]::Current
if ($listener.GetAccessStatus() -ne [Windows.UI.Notifications.Management.UserNotificationListenerAccessStatus]::Allowed) {
  Write-Output '[]'
  exit 0
}
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -like 'IAsyncOperation*'
})[0]
$op = $listener.GetNotificationsAsync([Windows.UI.Notifications.NotificationKinds]::Toast)
$netTask = $asTask.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.UI.Notifications.UserNotification]]).Invoke($null, @($op))
$netTask.Wait(3000) | Out-Null
$items = $netTask.Result
$out = @()
if ($null -ne $items) {
  foreach ($n in $items) {
    $appName = ''
    try { $appName = [string]$n.AppInfo.DisplayInfo.DisplayName } catch {}
    $appId = ''
    try { $appId = [string]$n.AppInfo.AppUserModelId } catch {}
    $lines = @()
    try {
      foreach ($b in $n.Notification.Visual.Bindings) {
        foreach ($t in $b.GetTextElements()) {
          if ($t.Text) { $lines += [string]$t.Text }
        }
      }
    } catch {}
    $out += [pscustomobject]@{
      id = [string]$n.Id
      app_name = $appName
      app_id = $appId
      lines = $lines
    }
  }
}
$out | ConvertTo-Json -Compress -Depth 4
"""


def classify_toast_source(app_name: str, app_id: str, lines: list[str]) -> str | None:
    """Map a Windows toast notification to an Alert Hub source ('whatsapp', 'gmail', etc.)."""
    joined = f"{app_name} {app_id}".lower()
    text_joined = " ".join(lines).lower()

    if "peter pool" in joined or "peterpool" in joined or "desktop agent reminder" in text_joined:
        return None
    if "whatsapp" in joined:
        return "whatsapp"
    if "gmail" in joined or "mail" in joined or "outlook" in joined:
        return "gmail"
    if ("chrome" in joined or "brave" in joined or "edge" in joined) and (
        "mail.google.com" in text_joined or "gmail" in text_joined
    ):
        return "gmail"
    return None


class WinToastWatcher:
    """Polls Windows UserNotificationListener for active WhatsApp / Gmail toast notifications."""

    def __init__(self) -> None:
        self._seen_ids: set[str] = set()
        self._baseline_done: bool = False
        self.last_error: str = ""
        self.available: bool = True

    def _fetch_raw_toasts(self) -> list[dict[str, Any]]:
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                _READ_TOASTS_PS,
            ],
            shell=False,
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if res.returncode != 0:
            self.last_error = res.stderr.strip()[:200]
            return []
        self.last_error = ""
        raw = (res.stdout or "").strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return [parsed]
        return parsed if isinstance(parsed, list) else []

    def poll(self) -> list[dict[str, Any]]:
        try:
            toasts = self._fetch_raw_toasts()
        except Exception as exc:
            self.last_error = str(exc)[:200]
            return []

        events: list[dict[str, Any]] = []
        current_ids: set[str] = set()
        for t in toasts:
            tid = str(t.get("id") or "")
            if not tid:
                continue
            current_ids.add(tid)
            if tid in self._seen_ids:
                continue
            self._seen_ids.add(tid)
            if not self._baseline_done:
                continue

            app_name = str(t.get("app_name") or "")
            app_id = str(t.get("app_id") or "")
            lines = [str(x).strip() for x in (t.get("lines") or []) if str(x).strip()]
            source = classify_toast_source(app_name, app_id, lines)
            if not source or not lines:
                continue

            sender = lines[0]
            title = lines[1] if len(lines) > 1 else lines[0]
            body = " — ".join(lines[2:]) if len(lines) > 2 else ""
            events.append(
                {
                    "source": source,
                    "external_id": f"wintoast:{source}:{tid}",
                    "sender": sender,
                    "title": title,
                    "body": body,
                }
            )

        self._baseline_done = True
        if len(self._seen_ids) > 400:
            self._seen_ids = current_ids
        return events
