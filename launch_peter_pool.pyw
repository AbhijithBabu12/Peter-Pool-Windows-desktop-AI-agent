"""Single-instance silent launcher for Peter Pool (Backend + Sky Bar + System Tray)."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path


def _ensure_runtime_python() -> None:
    """If launched with a Python install missing desktop deps (e.g. Py3.14 instead of Py3.10), switch cleanly."""
    required = ("httpx", "psutil", "webview", "win32gui")
    if all(importlib.util.find_spec(m) is not None for m in required):
        return
    if os.environ.get("PETER_POOL_REEXEC") == "1":
        msg = "Missing Peter Pool desktop packages (psutil, pywebview, pywin32, httpx). Run setup.bat or use Python 3.10."
        (Path(__file__).resolve().parent / "data").mkdir(parents=True, exist_ok=True)
        (Path(__file__).resolve().parent / "data" / "launcher.log").write_text(msg, encoding="utf-8")
        ctypes.windll.user32.MessageBoxW(0, msg, "Peter Pool Launcher Error", 0x10)
        raise SystemExit(1)

    is_pyw = Path(sys.executable).name.lower() == "pythonw.exe"
    exe_name = "pythonw.exe" if is_pyw else "python.exe"
    candidates = [
        Path(os.path.expandvars(rf"%LOCALAPPDATA%\Programs\Python\Python310\{exe_name}")),
        Path(os.path.expandvars(rf"%LOCALAPPDATA%\Programs\Python\Python312\{exe_name}")),
        Path(r"C:\Python310") / exe_name,
        Path(r"C:\Python312") / exe_name,
    ]
    for cand in candidates:
        if not cand.is_file() or str(cand).lower() == str(Path(sys.executable)).lower():
            continue
        probe_exe = str(cand.with_name("python.exe") if cand.with_name("python.exe").is_file() else cand)
        probe = subprocess.run(
            [probe_exe, "-c", "import httpx, psutil, webview, win32gui"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if probe.returncode == 0:
            env = dict(os.environ)
            env["PETER_POOL_REEXEC"] = "1"
            subprocess.Popen([str(cand), str(Path(__file__).resolve()), *sys.argv[1:]], env=env)
            raise SystemExit(0)

    msg = "No Python environment with Peter Pool dependencies (psutil, pywebview, pywin32, httpx) was found."
    ctypes.windll.user32.MessageBoxW(0, msg, "Peter Pool Launcher Error", 0x10)
    raise SystemExit(1)


_ensure_runtime_python()

import httpx
import psutil
import win32con
import win32gui


ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
LOG_FILE = DATA_DIR / "backend.log"
LAUNCHER_LOG = DATA_DIR / "launcher.log"
SIG_FILE = DATA_DIR / "running_sig.txt"
BACKEND_PID_FILE = DATA_DIR / "backend.pid"
HEALTH_URL = "http://127.0.0.1:8000/health"
MUTEX_NAME = "Global\\PeterPoolDesktopAgentMutex"
ERROR_ALREADY_EXISTS = 183


def _build_signature() -> str:
    parts: list[str] = []
    targets: list[Path] = [
        ROOT_DIR / "desktop_hud.py",
        ROOT_DIR / "hud_bridge.py",
        ROOT_DIR / "tray_win32.py",
        ROOT_DIR / "dynamic_island_win32.py",
        ROOT_DIR / "frontend" / "dist" / "index.html",
        *sorted((ROOT_DIR / "backend").rglob("*.py")),
    ]
    for p in targets:
        try:
            parts.append(f"{p.name}:{int(p.stat().st_mtime)}")
        except OSError:
            parts.append(f"{p.name}:0")
    return "|".join(parts)


def _is_backend_up() -> bool:
    try:
        resp = httpx.get(HEALTH_URL, timeout=1.0)
        return resp.status_code == 200
    except Exception:
        return False


def _kill_pid(pid_val: int) -> None:
    if not pid_val or pid_val == os.getpid():
        return
    handle = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid_val)
    if handle:
        ctypes.windll.kernel32.TerminateProcess(handle, 1)
        ctypes.windll.kernel32.CloseHandle(handle)


def _stop_existing_backend() -> None:
    """Terminate an older Peter Pool uvicorn backend so updated Python code loads cleanly."""
    killed_any = False
    if BACKEND_PID_FILE.is_file():
        try:
            old_pid = int(BACKEND_PID_FILE.read_text(encoding="utf-8").strip())
            _kill_pid(old_pid)
            killed_any = True
        except Exception:
            pass

    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid_val = int(proc.info["pid"])
            if pid_val == os.getpid():
                continue
            cmd = " ".join(proc.info.get("cmdline") or []).lower()
            if "uvicorn" in cmd and "main:app" in cmd and "8000" in cmd:
                _kill_pid(pid_val)
                killed_any = True
        except Exception:
            continue

    if killed_any:
        time.sleep(0.4)


def _wake_or_recover_existing_hud() -> bool:
    """Wake existing tray HUD if up-to-date & responsive; restart cleanly if hung or outdated."""
    try:
        sig_now = _build_signature()
        sig_running = SIG_FILE.read_text(encoding="utf-8").strip() if SIG_FILE.is_file() else ""
        stale_build = sig_running != sig_now

        tray_hwnd = win32gui.FindWindow("PeterPoolTrayWindow", "PeterPoolTray")
        hud_hwnd = win32gui.FindWindow(None, "Peter Pool")
        island_hwnd = win32gui.FindWindow(None, "Peter Pool Island")
        target = hud_hwnd or tray_hwnd or island_hwnd
        if target:
            res = ctypes.c_ulong()
            alive = ctypes.windll.user32.SendMessageTimeoutW(
                target, win32con.WM_NULL, 0, 0, 0x0002, 600, ctypes.byref(res)
            )
            if alive and not stale_build and tray_hwnd:
                win32gui.PostMessage(tray_hwnd, win32con.WM_USER + 30, 0, 0)
                return True
            # Existing HUD is hung or running an older build — terminate HUD and stale backend
            pid = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(target, ctypes.byref(pid))
            _kill_pid(int(pid.value))
            if stale_build:
                _stop_existing_backend()
            time.sleep(0.4)
    except Exception:
        pass
    return False


def _rotate_log(path: Path, max_bytes: int = 2 * 1024 * 1024) -> None:
    """Keep backend log bounded by rotating to a single .1 backup above max_bytes."""
    try:
        if path.is_file() and path.stat().st_size > max_bytes:
            backup = path.with_name(path.name + ".1")
            if backup.is_file():
                backup.unlink(missing_ok=True)
            path.replace(backup)
    except OSError:
        pass


def _start_backend() -> subprocess.Popen[bytes]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _rotate_log(LOG_FILE)
    log_handle = LOG_FILE.open("a", encoding="utf-8")

    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        py_console = exe.with_name("python.exe")
        python_exe = str(py_console if py_console.is_file() else exe)
    else:
        python_exe = str(exe)

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [
            python_exe,
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        cwd=str(ROOT_DIR),
        stdout=log_handle,
        stderr=log_handle,
        creationflags=creation_flags,
    )
    try:
        BACKEND_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    except Exception:
        pass
    return proc


def main() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PeterPool.DesktopAgent.1")
    except Exception:
        pass
    # Single-instance guard so repeated shortcut clicks wake the existing overlay or recover a hung one
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        if _wake_or_recover_existing_hud():
            return
        if mutex:
            ctypes.windll.kernel32.CloseHandle(mutex)
            mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)

    os.chdir(ROOT_DIR)
    if str(ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(ROOT_DIR))

    sig_now = _build_signature()
    sig_running = SIG_FILE.read_text(encoding="utf-8").strip() if SIG_FILE.is_file() else ""
    if sig_running != sig_now and _is_backend_up():
        _stop_existing_backend()

    spawned_proc: subprocess.Popen[bytes] | None = None
    if not _is_backend_up():
        spawned_proc = _start_backend()
        for _ in range(30):
            if _is_backend_up():
                break
            if spawned_proc.poll() is not None:
                break
            time.sleep(0.25)

    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SIG_FILE.write_text(sig_now, encoding="utf-8")
        from desktop_hud import SkyHudApp

        app = SkyHudApp()
        app.run()
    except Exception:
        import traceback

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        LAUNCHER_LOG.write_text(traceback.format_exc(), encoding="utf-8")
        raise
    finally:
        if mutex:
            ctypes.windll.kernel32.CloseHandle(mutex)
        if spawned_proc is not None and spawned_proc.poll() is None:
            spawned_proc.terminate()
            try:
                spawned_proc.wait(timeout=4)
            except Exception:
                spawned_proc.kill()


if __name__ == "__main__":
    main()
