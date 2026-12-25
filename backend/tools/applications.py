from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class AppSpec:
    canonical_name: str
    executables: tuple[str, ...] = ()
    process_names: tuple[str, ...] = ()
    uri: str | None = None
    shortcut_path: str | None = None
    allow_close: bool = True
    launch_args: tuple[str, ...] = ()


# Blocked binaries that must never be launched or killed via Start Menu discovery
BLOCKED_EXECUTABLES = {
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "regedit.exe",
    "diskpart.exe",
    "format.com",
    "taskmgr.exe",
    "mmc.exe",
    "control.exe",
}

BLOCKED_CLOSE_PROCESSES = {
    "explorer.exe",
    "csrss.exe",
    "winlogon.exe",
    "svchost.exe",
    "lsass.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
}

ALLOWED_APPS: dict[str, AppSpec] = {
    "notepad": AppSpec("Notepad", ("notepad.exe",), ("notepad.exe",)),
    "calculator": AppSpec("Calculator", ("calc.exe",), ("CalculatorApp.exe", "calc.exe")),
    "calc": AppSpec("Calculator", ("calc.exe",), ("CalculatorApp.exe", "calc.exe")),
    "paint": AppSpec("Paint", ("mspaint.exe",), ("mspaint.exe",)),
    "mspaint": AppSpec("Paint", ("mspaint.exe",), ("mspaint.exe",)),
    "vscode": AppSpec("VS Code", ("code", "code.cmd"), ("Code.exe",)),
    "code": AppSpec("VS Code", ("code", "code.cmd"), ("Code.exe",)),
    "vs code": AppSpec("VS Code", ("code", "code.cmd"), ("Code.exe",)),
    "explorer": AppSpec("File Explorer", ("explorer.exe",), ("explorer.exe",), allow_close=False),
    "file explorer": AppSpec("File Explorer", ("explorer.exe",), ("explorer.exe",), allow_close=False),
    "my computer": AppSpec("This PC", ("explorer.exe",), ("explorer.exe",), allow_close=False, launch_args=("shell:MyComputerFolder",)),
    "this pc": AppSpec("This PC", ("explorer.exe",), ("explorer.exe",), allow_close=False, launch_args=("shell:MyComputerFolder",)),
    "computer": AppSpec("This PC", ("explorer.exe",), ("explorer.exe",), allow_close=False, launch_args=("shell:MyComputerFolder",)),
    "chrome": AppSpec(
        "Google Chrome",
        (
            "chrome.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ),
        ("chrome.exe",),
    ),
    "google chrome": AppSpec(
        "Google Chrome",
        (
            "chrome.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ),
        ("chrome.exe",),
    ),
    "edge": AppSpec(
        "Microsoft Edge",
        (
            "msedge.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ),
        ("msedge.exe",),
    ),
    "microsoft edge": AppSpec(
        "Microsoft Edge",
        (
            "msedge.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ),
        ("msedge.exe",),
    ),
    "brave": AppSpec(
        "Brave",
        (
            "brave.exe",
            r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
        ("brave.exe",),
    ),
    "brave browser": AppSpec(
        "Brave",
        (
            "brave.exe",
            r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
        ("brave.exe",),
    ),
    "spotify": AppSpec(
        "Spotify",
        ("Spotify.exe",),
        ("Spotify.exe",),
        uri="spotify:",
    ),
    "whatsapp": AppSpec(
        "WhatsApp",
        ("WhatsApp.exe",),
        ("WhatsApp.exe", "WhatsApp.Root.exe"),
        uri="whatsapp:",
    ),
    "discord": AppSpec(
        "Discord",
        ("Discord.exe",),
        ("Discord.exe",),
    ),
    "settings": AppSpec(
        "Windows Settings",
        (),
        ("SystemSettings.exe",),
        uri="ms-settings:",
    ),
    "windows settings": AppSpec(
        "Windows Settings",
        (),
        ("SystemSettings.exe",),
        uri="ms-settings:",
    ),
    "word": AppSpec("Microsoft Word", ("WINWORD.EXE",), ("WINWORD.EXE",)),
    "excel": AppSpec("Microsoft Excel", ("EXCEL.EXE",), ("EXCEL.EXE",)),
    "powerpoint": AppSpec("Microsoft PowerPoint", ("POWERPNT.EXE",), ("POWERPNT.EXE",)),
    "vlc": AppSpec(
        "VLC Media Player",
        ("vlc.exe", r"C:\Program Files\VideoLAN\VLC\vlc.exe"),
        ("vlc.exe",),
    ),
    "snipping tool": AppSpec("Snipping Tool", ("SnippingTool.exe",), ("SnippingTool.exe",)),
}

_DISCOVERED_CACHE: dict[str, AppSpec] | None = None


def _start_menu_dirs() -> list[Path]:
    dirs: list[Path] = []
    for env_key, sub in (
        ("ProgramData", r"Microsoft\Windows\Start Menu\Programs"),
        ("APPDATA", r"Microsoft\Windows\Start Menu\Programs"),
    ):
        base = os.getenv(env_key)
        if base:
            p = Path(base) / sub
            if p.is_dir():
                dirs.append(p)
    return dirs


def discover_start_menu_apps(force_refresh: bool = False) -> dict[str, AppSpec]:
    """Scan Start Menu .lnk shortcuts into safe AppSpecs, skipping admin/system binaries."""
    global _DISCOVERED_CACHE
    if _DISCOVERED_CACHE is not None and not force_refresh:
        return _DISCOVERED_CACHE

    found: dict[str, AppSpec] = {}
    shell = None
    try:
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
    except Exception:
        shell = None

    for root_dir in _start_menu_dirs():
        for lnk in root_dir.rglob("*.lnk"):
            stem = lnk.stem.strip()
            key = stem.lower()
            if not key or "uninstall" in key or "help" in key or "readme" in key:
                continue

            target_exe = ""
            if shell is not None:
                try:
                    shortcut = shell.CreateShortCut(str(lnk))
                    target_exe = str(shortcut.Targetpath or "").strip()
                except Exception:
                    target_exe = ""

            target_name = Path(target_exe).name.lower() if target_exe else ""
            if target_name in BLOCKED_EXECUTABLES:
                continue

            is_pe_binary = target_name.endswith((".exe", ".cmd", ".bat"))
            proc_names = (Path(target_exe).name,) if target_name.endswith(".exe") else ()
            allow_close = target_name not in BLOCKED_CLOSE_PROCESSES
            found[key] = AppSpec(
                canonical_name=stem,
                executables=(target_exe,) if is_pe_binary else (),
                process_names=proc_names,
                shortcut_path=str(lnk),
                allow_close=allow_close,
            )

    _DISCOVERED_CACHE = found
    return found


def resolve_app(name: str) -> AppSpec:
    key = name.strip().lower()
    if not key:
        raise ValueError("Application name cannot be empty.")

    if key in ALLOWED_APPS:
        return ALLOWED_APPS[key]

    discovered = discover_start_menu_apps()
    if key in discovered:
        return discovered[key]

    # Partial match against discovered Start Menu apps (e.g. "obs" -> "obs studio")
    for app_key, spec in discovered.items():
        if key in app_key:
            return spec

    raise ValueError(
        f"Application '{name}' was not found in allowed or Start Menu apps."
    )


def _find_executable(candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        if not candidate:
            continue
        expanded = os.path.expandvars(candidate)
        if Path(expanded).is_file():
            return expanded
        found = shutil.which(expanded)
        if found:
            return found
    return None


def open_browser_url(browser_name: str, url: str) -> dict[str, Any]:
    """Open an http/https URL specifically in Brave, Chrome, or Edge."""
    spec = resolve_app(browser_name)
    exe = _find_executable(spec.executables)
    if exe:
        proc = subprocess.Popen(
            [exe, url],
            shell=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {"browser": spec.canonical_name, "url": url, "pid": proc.pid, "opened": True}

    if spec.shortcut_path and Path(spec.shortcut_path).is_file():
        proc = subprocess.Popen(
            ["cmd", "/c", "start", "", spec.shortcut_path, url],
            shell=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {"browser": spec.canonical_name, "url": url, "pid": proc.pid, "opened": True}

    raise FileNotFoundError(f"Browser '{spec.canonical_name}' executable was not found on this PC.")


def _chrome_local_state_path() -> Path:
    return Path(os.getenv("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data" / "Local State"


def list_chrome_profiles() -> list[dict[str, str]]:
    """Read Chrome's User Data/Local State profile names and directories."""
    local_state = _chrome_local_state_path()
    if not local_state.is_file():
        return []
    try:
        data = json.loads(local_state.read_text(encoding="utf-8", errors="replace"))
        cache = data.get("profile", {}).get("info_cache", {})
        if not isinstance(cache, dict):
            return []
        profiles: list[dict[str, str]] = []
        for directory, info in cache.items():
            if not isinstance(info, dict):
                continue
            profiles.append(
                {
                    "directory": str(directory),
                    "name": str(info.get("name") or "").strip(),
                    "gaia_name": str(info.get("gaia_name") or "").strip(),
                    "user_name": str(info.get("user_name") or "").strip(),
                }
            )
        return profiles
    except Exception:
        return []


def resolve_chrome_profile(profile: str) -> dict[str, str]:
    """Match a spoken/typed Chrome profile name ('Mclovin', 'Person 1', 'Work', etc.)."""
    q = profile.strip().lower()
    if not q:
        raise ValueError("Chrome profile name cannot be empty.")

    profiles = list_chrome_profiles()
    if not profiles:
        raise ValueError("No Chrome profiles found on this PC.")

    # Pass 1: exact match on profile name, directory, gaia_name, or email prefix
    for item in profiles:
        fields = [
            item["directory"].lower(),
            item["name"].lower(),
            item["gaia_name"].lower(),
            item["user_name"].split("@")[0].lower() if item["user_name"] else "",
        ]
        if q in fields:
            return item

    # Pass 2: partial match
    for item in profiles:
        haystack = " ".join(
            [item["name"].lower(), item["gaia_name"].lower(), item["directory"].lower()]
        )
        if q in haystack:
            return item

    available = ", ".join(p["name"] or p["directory"] for p in profiles)
    raise ValueError(f"Chrome profile '{profile}' not found. Available: {available}.")


def open_chrome_profile(profile: str, url: str | None = None) -> dict[str, Any]:
    """Open Google Chrome directly into a named Chrome profile (optionally to a URL)."""
    matched = resolve_chrome_profile(profile)
    chrome_spec = ALLOWED_APPS["chrome"]
    exe = _find_executable(chrome_spec.executables)
    if not exe:
        raise FileNotFoundError("Google Chrome executable could not be found on this PC.")

    cmd = [exe, f"--profile-directory={matched['directory']}"]
    if url:
        cmd.append(url)
    proc = subprocess.Popen(
        cmd,
        shell=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {
        "application": "Google Chrome",
        "profile_directory": matched["directory"],
        "profile_name": matched["name"] or matched["directory"],
        "url": url,
        "pid": proc.pid,
        "status": "launched",
    }


def list_known_apps() -> dict[str, Any]:
    """Return built-in allowlisted apps plus discovered Start Menu apps."""
    builtin = sorted({spec.canonical_name for spec in ALLOWED_APPS.values()})
    discovered = sorted({spec.canonical_name for spec in discover_start_menu_apps().values()})
    return {"builtin": builtin, "start_menu": discovered[:60]}


def open_application(application: str, profile: str | None = None) -> dict[str, Any]:
    """Launch an allowlisted or safe Start Menu Windows application."""
    spec = resolve_app(application)

    if profile and spec.canonical_name == "Google Chrome":
        return open_chrome_profile(profile)

    # 1. Explicit executable if available
    exe = _find_executable(spec.executables)
    if exe:
        try:
            proc = subprocess.Popen(
                [exe, *spec.launch_args],
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return {
                "application": spec.canonical_name,
                "pid": proc.pid,
                "method": "executable",
                "status": "launched",
            }
        except OSError:
            if not (spec.shortcut_path and Path(spec.shortcut_path).is_file()) and not spec.uri:
                raise

    # 2. Start Menu shortcut (.lnk)
    if spec.shortcut_path and Path(spec.shortcut_path).is_file():
        os.startfile(spec.shortcut_path)
        return {
            "application": spec.canonical_name,
            "method": "shortcut",
            "status": "launched",
        }

    # 3. Safe URI protocol (e.g. spotify:, whatsapp:, ms-settings:)
    if spec.uri:
        os.startfile(spec.uri)
        return {
            "application": spec.canonical_name,
            "method": "uri",
            "status": "launched",
        }

    # 4. Last check: Start Menu shortcut matching canonical name
    discovered = discover_start_menu_apps()
    for dspec in discovered.values():
        if spec.canonical_name.lower() in dspec.canonical_name.lower() and dspec.shortcut_path:
            os.startfile(dspec.shortcut_path)
            return {
                "application": spec.canonical_name,
                "method": "shortcut",
                "status": "launched",
            }

    raise FileNotFoundError(
        f"'{spec.canonical_name}' is recognized, but no executable, shortcut, or URI was found on this PC."
    )


def close_application(application: str) -> dict[str, Any]:
    """Close an allowlisted or safe discovered Windows application by process name."""
    spec = resolve_app(application)
    if not spec.allow_close:
        raise PermissionError(f"Closing '{spec.canonical_name}' is blocked for safety.")

    if not spec.process_names:
        raise ValueError(f"No known process image name to close '{spec.canonical_name}'.")

    closed_processes: list[str] = []
    for proc_name in spec.process_names:
        if proc_name.lower() in BLOCKED_CLOSE_PROCESSES:
            raise PermissionError(f"Closing '{proc_name}' is blocked for safety.")
        result = subprocess.run(
            ["taskkill", "/IM", proc_name, "/T", "/F"],
            shell=False,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            closed_processes.append(proc_name)

    return {
        "application": spec.canonical_name,
        "closed": bool(closed_processes),
        "processes": closed_processes,
    }
