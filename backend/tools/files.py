from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any
import winreg

from backend.config import get_settings


MEDIA_EXTENSIONS = frozenset({
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".ts",
    ".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg", ".opus",
})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".ts"})

_USER_LIBRARY_SUBDIRS: dict[str, str] = {
    "videos": "Videos",
    "video": "Videos",
    "movies": "Videos",
    "downloads": "Downloads",
    "download": "Downloads",
    "documents": "Documents",
    "document": "Documents",
    "docs": "Documents",
    "desktop": "Desktop",
    "pictures": "Pictures",
    "picture": "Pictures",
    "photos": "Pictures",
    "music": "Music",
    "songs": "Music",
}

_WIN_SHELL_FOLDER_KEYS: dict[str, str] = {
    "Pictures": "My Pictures",
    "Desktop": "Desktop",
    "Documents": "Personal",
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "Videos": "My Video",
    "Music": "My Music",
}

_BLOCKED_SYSTEM_PREFIXES = (
    r"c:\windows",
    r"c:\program files",
    r"c:\program files (x86)",
    r"c:\programdata",
)


def get_known_user_folder(kind: str) -> Path:
    """Resolve user's real Windows library folder (handles OneDrive redirection cleanly)."""
    canonical = _USER_LIBRARY_SUBDIRS.get(kind.strip().lower(), kind.strip().title())
    home = Path.home()
    if home.resolve() != Path(os.path.expanduser("~")).resolve():
        for cand in (home / "OneDrive" / canonical, home / canonical):
            if cand.is_dir():
                return cand.resolve()
        return (home / canonical).resolve()

    reg_key = _WIN_SHELL_FOLDER_KEYS.get(canonical)
    if reg_key:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                raw_val, _ = winreg.QueryValueEx(key, reg_key)
                expanded = Path(os.path.expandvars(str(raw_val))).expanduser()
                if expanded.is_dir():
                    return expanded.resolve()
        except OSError:
            pass

    for cand in (home / "OneDrive" / canonical, home / canonical):
        if cand.is_dir():
            return cand.resolve()
    return (home / canonical).resolve()


def get_screenshots_dir() -> Path:
    """Ensure and return the user's Pictures/Peter_pool_screenshots folder."""
    base = get_known_user_folder("pictures")
    target = (base / "Peter_pool_screenshots").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def resolve_safe_path(raw_path: str, allowed_dirs: list[Path] | None = None) -> Path:
    """Resolve a path and enforce that it stays inside an approved directory."""
    dirs = allowed_dirs or get_settings().resolved_allowed_dirs()
    for base in dirs:
        base.mkdir(parents=True, exist_ok=True)

    cleaned = raw_path.strip()
    if not cleaned:
        raise ValueError("Path cannot be empty.")

    candidate = Path(cleaned)
    resolved = candidate.resolve() if candidate.is_absolute() else (dirs[0] / candidate).resolve()

    for allowed in dirs:
        if resolved.is_relative_to(allowed):
            return resolved

    allowed_display = ", ".join(str(d) for d in dirs)
    raise PermissionError(
        f"Access denied for '{raw_path}'. Paths must stay inside allowed directories: {allowed_display}."
    )


def _is_blocked_system_path(candidate: Path) -> bool:
    low = str(candidate.resolve()).lower().rstrip("\\/")
    return any(low == prefix or low.startswith(prefix + "\\") for prefix in _BLOCKED_SYSTEM_PREFIXES)


def resolve_creatable_dir(location: str, allowed_dirs: list[Path] | None = None) -> Path:
    """Resolve a File Explorer target folder for creating files/folders (Desktop, Downloads, full path, etc.)."""
    cleaned = _clean_folder_alias(location)
    low = cleaned.lower()
    if not cleaned:
        raise ValueError("Creation location cannot be empty.")
    if ".." in Path(location).parts:
        raise PermissionError(f"Access denied for '{location}'. Parent traversal is not allowed.")

    if low in ("workspace", "peter pool workspace"):
        dirs = allowed_dirs or get_settings().resolved_allowed_dirs()
        dirs[0].mkdir(parents=True, exist_ok=True)
        return dirs[0].resolve()
    if low in ("home", "user"):
        return Path.home().resolve()
    if low in ("peter_pool_screenshots", "peter pool screenshots", "screenshots"):
        return get_screenshots_dir()
    if low in _USER_LIBRARY_SUBDIRS:
        target = get_known_user_folder(low)
        target.mkdir(parents=True, exist_ok=True)
        return target

    # Support "<subfolder> in <library>"
    in_match = re.fullmatch(r"(.+?)\s+(?:in|inside|under)\s+(.+)", cleaned, flags=re.IGNORECASE)
    if in_match:
        sub = _clean_folder_alias(in_match.group(1))
        base_dir = resolve_creatable_dir(in_match.group(2), allowed_dirs=allowed_dirs)
        if ".." in Path(sub).parts:
            raise PermissionError(f"Access denied for '{location}'.")
        return (base_dir / sub).resolve()

    cand = Path(cleaned).expanduser()
    if cand.is_absolute():
        resolved = cand.resolve()
        if _is_blocked_system_path(resolved):
            raise PermissionError(f"Access denied for system path '{location}'.")
        return resolved

    # Relative subfolder inside known user libraries or allowed dirs
    for root in _user_library_roots(allowed_dirs):
        try:
            for item in root.iterdir():
                if item.is_dir() and low == item.name.lower():
                    return item.resolve()
        except OSError:
            continue
    return _resolve_user_folder(cleaned, allowed_dirs=allowed_dirs)


def _resolve_create_target(
    path: str,
    location: str = "",
    allowed_dirs: list[Path] | None = None,
) -> Path:
    cleaned = path.strip()
    if not cleaned:
        raise ValueError("Path cannot be empty.")
    if ".." in Path(cleaned).parts:
        raise PermissionError(f"Access denied for '{path}'. Parent traversal is not allowed.")

    if not location.strip() and allowed_dirs is not None:
        return resolve_safe_path(cleaned, allowed_dirs=allowed_dirs)

    if location.strip():
        base_dir = resolve_creatable_dir(location, allowed_dirs=allowed_dirs)
        cand = Path(cleaned)
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        if _is_blocked_system_path(target) or (not cand.is_absolute() and not target.is_relative_to(base_dir)):
            raise PermissionError(f"Access denied for '{path}' inside '{location}'.")
        return target

    # Explicit user library prefix (e.g. "Desktop/notes.txt" or "C:\\Users\\...\\foo")
    cand = Path(cleaned).expanduser()
    if cand.is_absolute():
        resolved = cand.resolve()
        if _is_blocked_system_path(resolved):
            raise PermissionError(f"Access denied for system path '{path}'.")
        user_roots = _user_library_roots(allowed_dirs)
        if any(resolved.is_relative_to(root) for root in user_roots):
            return resolved
        return resolve_safe_path(cleaned, allowed_dirs=allowed_dirs)

    first_part = cand.parts[0].lower() if cand.parts else ""
    if first_part in _USER_LIBRARY_SUBDIRS and len(cand.parts) >= 2:
        base_dir = get_known_user_folder(first_part)
        rel_tail = Path(*cand.parts[1:])
        target = (base_dir / rel_tail).resolve()
        if not target.is_relative_to(base_dir):
            raise PermissionError(f"Access denied for '{path}'.")
        return target

    return resolve_safe_path(cleaned, allowed_dirs=allowed_dirs)


def create_folder(
    path: str,
    location: str = "",
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    target = _resolve_create_target(path, location=location, allowed_dirs=allowed_dirs)
    target.mkdir(parents=True, exist_ok=True)
    return {"path": str(target), "created": True}


def create_file(
    path: str,
    content: str = "",
    location: str = "",
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    target = _resolve_create_target(path, location=location, allowed_dirs=allowed_dirs)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"path": str(target), "bytes_written": len(content.encode("utf-8"))}


def write_file(
    path: str,
    content: str,
    append: bool = False,
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    target = resolve_safe_path(path, allowed_dirs=allowed_dirs)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with target.open(mode, encoding="utf-8") as f:
        f.write(content)
    return {
        "path": str(target),
        "append": append,
        "bytes_written": len(content.encode("utf-8")),
    }


def read_file(
    path: str,
    max_chars: int = 2000,
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    target = resolve_safe_path(path, allowed_dirs=allowed_dirs)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found: {target}")
    text = target.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > max_chars
    return {
        "path": str(target),
        "content": text[:max_chars],
        "truncated": truncated,
    }


def _clean_folder_alias(raw: str) -> str:
    cleaned = re.sub(r"^(?:the|my)\s+", "", raw.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+(?:folder|directory|dir)$", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def _user_library_roots(allowed_dirs: list[Path] | None = None) -> list[Path]:
    dirs = list(allowed_dirs or get_settings().resolved_allowed_dirs())
    home = Path.home()
    for sub in ("Videos", "Downloads", "Documents", "Desktop", "Pictures", "Music"):
        for cand in (get_known_user_folder(sub), (home / sub).resolve()):
            if cand.exists() and cand not in dirs:
                dirs.append(cand)
    return dirs


def _resolve_user_folder(raw_folder: str, allowed_dirs: list[Path] | None = None) -> Path:
    """Resolve a friendly user folder name ('videos', 'downloads', 'Marvel in videos', etc.) safely."""
    dirs = allowed_dirs or get_settings().resolved_allowed_dirs()
    alias = _clean_folder_alias(raw_folder)
    low = alias.lower()
    if not low:
        raise ValueError("Folder name cannot be empty.")
    if ".." in Path(raw_folder).parts:
        raise PermissionError(f"Access denied for '{raw_folder}'. Parent traversal is not allowed.")

    home = Path.home()
    if low in ("workspace", "projects", "project"):
        dirs[0].mkdir(parents=True, exist_ok=True)
        return dirs[0].resolve()
    if low in ("home", "user"):
        return home.resolve()
    if low in ("peter_pool_screenshots", "peter pool screenshots", "screenshots"):
        return get_screenshots_dir()

    if low in _USER_LIBRARY_SUBDIRS:
        target = get_known_user_folder(low)
        if target.is_dir():
            return target
        raise FileNotFoundError(f"Folder '{target}' does not exist.")

    # Support "<subfolder> in <library>" (e.g. "Marvel in videos")
    in_match = re.fullmatch(r"(.+?)\s+(?:in|inside|under)\s+(.+)", alias, flags=re.IGNORECASE)
    if in_match:
        sub_needle = _clean_folder_alias(in_match.group(1)).lower()
        base_dir = _resolve_user_folder(in_match.group(2), allowed_dirs=dirs)
        for item in base_dir.iterdir():
            if item.is_dir() and sub_needle in item.name.lower():
                return item.resolve()
        raise FileNotFoundError(f"Subfolder '{in_match.group(1)}' was not found in '{base_dir}'.")

    # Direct relative or allowed-root path
    candidate = Path(alias)
    if candidate.is_absolute():
        resolved = candidate.resolve()
        for root in _user_library_roots(dirs):
            if resolved.is_relative_to(root) and resolved.is_dir():
                return resolved
        raise PermissionError(f"Access denied for folder '{raw_folder}'.")

    # Check workspace + user library subdirs (e.g. "Marvel", "screenshots")
    roots = _user_library_roots(dirs)
    for root in roots:
        direct = (root / alias).resolve()
        if direct.is_relative_to(root) and direct.is_dir():
            return direct
    for root in roots:
        try:
            for item in root.iterdir():
                if item.is_dir() and low == item.name.lower():
                    return item.resolve()
        except OSError:
            continue
    for root in roots:
        try:
            for item in root.iterdir():
                if item.is_dir() and low in item.name.lower():
                    return item.resolve()
        except OSError:
            continue

    raise FileNotFoundError(f"Could not find folder '{raw_folder}'.")


def resolve_readable_path(raw_path: str, allowed_dirs: list[Path] | None = None) -> Path:
    """Resolve paths inside allowed workspace OR standard user libraries (Videos, Downloads, Documents, etc.)."""
    cleaned = raw_path.strip()
    if cleaned in ("", "."):
        return resolve_safe_path(raw_path or ".", allowed_dirs=allowed_dirs)
    try:
        return resolve_safe_path(cleaned, allowed_dirs=allowed_dirs)
    except PermissionError:
        return _resolve_user_folder(cleaned, allowed_dirs=allowed_dirs)


def open_folder(folder: str, allowed_dirs: list[Path] | None = None) -> dict[str, Any]:
    """Open a workspace or standard Windows user folder directly in File Explorer."""
    target = _resolve_user_folder(folder, allowed_dirs=allowed_dirs)
    subprocess.Popen(
        ["explorer.exe", str(target)],
        shell=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"folder": target.name, "path": str(target), "opened": True}


def _score_local_media_match(query_tokens: list[str], cleaned_query: str, path: Path) -> float:
    norm_name = re.sub(r"[^a-z0-9]+", " ", path.stem.lower()).strip()
    norm_parent = re.sub(r"[^a-z0-9]+", " ", path.parent.name.lower()).strip()
    combined = f"{norm_parent} {norm_name}".strip()
    if not combined:
        return 0.0

    score = 0.0
    if cleaned_query in norm_name:
        score += 120.0
    elif cleaned_query in combined:
        score += 95.0

    if query_tokens:
        hits = sum(1 for tok in query_tokens if tok in combined)
        if hits == len(query_tokens):
            score += 75.0
        elif hits > 0:
            score += 40.0 * (hits / len(query_tokens))
        else:
            from difflib import SequenceMatcher

            ratio = SequenceMatcher(None, cleaned_query, norm_name).ratio()
            if ratio < 0.62:
                return 0.0
            score += ratio * 55.0

    if path.suffix.lower() in VIDEO_EXTENSIONS:
        score += 15.0
    if any(bad in norm_name.split() for bad in ("sample", "trailer")):
        score -= 55.0

    try:
        size_mb = min(path.stat().st_size / (1024.0 * 1024.0), 4000.0)
        score += size_mb * 0.004
    except OSError:
        pass
    return score


def play_local_media(
    query: str = "",
    folder: str = "",
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """Find and play a local movie, video, or audio file from Videos/Downloads/workspace."""
    dirs = allowed_dirs or get_settings().resolved_allowed_dirs()
    if folder.strip():
        roots = [_resolve_user_folder(folder, allowed_dirs=dirs)]
    else:
        roots = _user_library_roots(dirs)

    cleaned = re.sub(
        r"\b(the|my|a|movie|film|video|videos|song|track|file|local|locally|folder|directory|from|in)\b",
        " ",
        query.lower(),
    )
    cleaned_query = re.sub(r"[^a-z0-9]+", " ", cleaned).strip()
    query_tokens = [t for t in cleaned_query.split() if len(t) >= 2] or ([cleaned_query] if cleaned_query else [])

    candidates: list[tuple[float, Path]] = []
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for item in root.rglob("*"):
                if not item.is_file() or item.suffix.lower() not in MEDIA_EXTENSIONS:
                    continue
                if not cleaned_query:
                    try:
                        mtime = item.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    candidates.append((mtime, item))
                else:
                    sc = _score_local_media_match(query_tokens, cleaned_query, item)
                    if sc >= 55.0:
                        candidates.append((sc, item))
        except OSError:
            continue

    if not candidates:
        where = ", ".join(str(r) for r in roots[:3])
        raise FileNotFoundError(
            f"No local media file matching '{cleaned_query or query}' was found in {where}."
        )

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    chosen = candidates[0][1]

    launched_with = "default"
    try:
        from backend.tools import applications

        spec = applications.resolve_app("vlc")
        vlc_exe = applications._find_executable(spec.executables)
        if vlc_exe:
            subprocess.Popen(
                [vlc_exe, str(chosen)],
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            launched_with = "VLC"
        else:
            os.startfile(str(chosen))
    except Exception:
        os.startfile(str(chosen))

    return {
        "file": chosen.name,
        "path": str(chosen),
        "folder": str(chosen.parent),
        "player": launched_with,
        "playing": True,
    }


def list_files(
    path: str = ".",
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    target = resolve_readable_path(path, allowed_dirs=allowed_dirs)
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError(f"Directory not found: {target}")
    entries = sorted(
        (
            {"name": p.name, "type": "dir" if p.is_dir() else "file"}
            for p in target.iterdir()
        ),
        key=lambda item: (item["type"] != "dir", item["name"].lower()),
    )
    return {"path": str(target), "entries": entries[:50]}


def search_files(
    query: str,
    path: str = ".",
    allowed_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """Search allowed workspace folders (or Videos/Downloads/Desktop) for matching items, newest first."""
    target = resolve_readable_path(path, allowed_dirs=allowed_dirs)
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError(f"Directory not found: {target}")

    needle = query.strip().lower()
    if not needle:
        raise ValueError("Search query cannot be empty.")

    matches: list[tuple[float, dict[str, Any]]] = []
    for item in target.rglob("*"):
        if needle in item.name.lower():
            try:
                mtime = item.stat().st_mtime
            except OSError:
                mtime = 0.0
            matches.append(
                (
                    mtime,
                    {
                        "name": item.name,
                        "path": str(item),
                        "type": "dir" if item.is_dir() else "file",
                    },
                )
            )

    matches.sort(key=lambda pair: pair[0], reverse=True)
    return {
        "query": query,
        "root": str(target),
        "matches": [m[1] for m in matches[:25]],
    }
