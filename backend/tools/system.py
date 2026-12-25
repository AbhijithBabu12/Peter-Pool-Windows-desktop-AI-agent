from __future__ import annotations

import ctypes
import shutil
from datetime import datetime
from typing import Any


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def get_current_time() -> dict[str, Any]:
    """Return the local date, time, and weekday."""
    now = datetime.now().astimezone()
    return {
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%I:%M %p").lstrip("0"),
        "time_24h": now.strftime("%H:%M:%S"),
        "weekday": now.strftime("%A"),
        "iso": now.isoformat(timespec="seconds"),
    }


def get_system_info() -> dict[str, Any]:
    """Return lightweight Windows memory, disk, and battery metrics via stdlib/Win32."""
    disk = shutil.disk_usage(".")
    info: dict[str, Any] = {
        "disk_total_gb": round(disk.total / (1024 ** 3), 2),
        "disk_free_gb": round(disk.free / (1024 ** 3), 2),
    }

    try:
        mem = _MemoryStatusEx()
        mem.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            info["ram_total_gb"] = round(mem.ullTotalPhys / (1024 ** 3), 2)
            info["ram_available_gb"] = round(mem.ullAvailPhys / (1024 ** 3), 2)
            info["ram_used_percent"] = int(mem.dwMemoryLoad)
    except Exception:
        pass

    try:
        power = _SystemPowerStatus()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
            if power.BatteryLifePercent <= 100:
                info["battery_percent"] = int(power.BatteryLifePercent)
            info["power_plugged"] = power.ACLineStatus == 1
    except Exception:
        pass

    return info
