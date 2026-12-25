"""Install Desktop, Start Menu, and optional Windows Startup shortcuts for Peter Pool."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import win32com.client


ROOT_DIR = Path(__file__).resolve().parent
LAUNCHER = ROOT_DIR / "launch_peter_pool.pyw"
ICON_FILE = ROOT_DIR / "assests" / "peter_pool.ico"


def _pythonw_executable() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        pyw = exe.with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return str(exe)


def create_shortcut(shell: object, target_lnk: Path, pythonw: str) -> None:
    target_lnk.parent.mkdir(parents=True, exist_ok=True)
    shortcut = shell.CreateShortCut(str(target_lnk))  # type: ignore[attr-defined]
    shortcut.Targetpath = pythonw
    shortcut.Arguments = f'"{LAUNCHER}"'
    shortcut.WorkingDirectory = str(ROOT_DIR)
    shortcut.Description = "Peter Pool — Voice & Desktop AI Agent (Ctrl+Shift+Space)"
    icon_target = str(ICON_FILE) if ICON_FILE.is_file() else pythonw
    shortcut.IconLocation = f"{icon_target},0"
    shortcut.save()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create Windows shortcuts for Peter Pool.")
    parser.add_argument(
        "--startup",
        action="store_true",
        help="Also add Peter Pool to Windows Startup folder so it starts automatically on login.",
    )
    args = parser.parse_args()

    shell = win32com.client.Dispatch("WScript.Shell")
    pythonw = _pythonw_executable()

    real_desktop = Path(shell.SpecialFolders("Desktop"))
    programs_dir = Path(shell.SpecialFolders("Programs"))
    startup_dir = Path(shell.SpecialFolders("Startup"))

    # Clean up older non-OneDrive shortcut if different from active Desktop
    fallback_desktop_lnk = Path.home() / "Desktop" / "Peter Pool.lnk"
    if fallback_desktop_lnk.parent != real_desktop and fallback_desktop_lnk.is_file():
        fallback_desktop_lnk.unlink()

    desktop_lnk = real_desktop / "Peter Pool.lnk"
    create_shortcut(shell, desktop_lnk, pythonw)
    print(f"Created Desktop shortcut: {desktop_lnk}")

    if programs_dir.exists():
        start_menu_lnk = programs_dir / "Peter Pool.lnk"
        create_shortcut(shell, start_menu_lnk, pythonw)
        print(f"Created Start Menu shortcut: {start_menu_lnk}")

    if args.startup and startup_dir.exists():
        startup_lnk = startup_dir / "Peter Pool.lnk"
        create_shortcut(shell, startup_lnk, pythonw)
        print(f"Created Startup shortcut: {startup_lnk}")


if __name__ == "__main__":
    main()
