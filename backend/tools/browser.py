from __future__ import annotations

import re
import webbrowser
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx


_SEARCH_URLS = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "github": "https://github.com/search?q={q}",
    "bing": "https://www.bing.com/search?q={q}",
}


def _open_browser_url(url: str, profile: str | None = None, browser: str | None = None) -> str | None:
    if profile and (not browser or "chrome" in browser.lower()):
        try:
            from backend.tools import applications

            applications.open_chrome_profile(profile, url=url)
            return "Google Chrome"
        except Exception:
            pass
    if browser:
        from backend.tools import applications

        res = applications.open_browser_url(browser, url)
        return str(res.get("browser") or browser)
    webbrowser.open(url)
    return None


def open_url(url: str, profile: str | None = None, browser: str | None = None) -> dict[str, Any]:
    """Open an http/https URL in the default browser, a Chrome profile, or Brave/Edge."""
    raw = url.strip()
    if not raw:
        raise ValueError("URL cannot be empty.")

    initial = urlparse(raw)
    if not initial.scheme:
        raw = f"https://{raw}"

    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Only http:// and https:// URLs are allowed (got '{url}').")

    used_browser = _open_browser_url(raw, profile=profile, browser=browser)
    return {"url": raw, "profile": profile, "browser": used_browser, "opened": True}


def web_search(
    query: str,
    engine: str = "google",
    profile: str | None = None,
    browser: str | None = None,
) -> dict[str, Any]:
    """Open a web or YouTube search in the default browser, Chrome profile, or Brave/Edge."""
    clean_query = query.strip()
    if not clean_query:
        raise ValueError("Search query cannot be empty.")

    eng = engine.strip().lower() or "google"
    template = _SEARCH_URLS.get(eng)
    if template is None:
        supported = ", ".join(sorted(_SEARCH_URLS.keys()))
        raise ValueError(f"Unsupported search engine '{engine}'. Supported: {supported}.")

    url = template.format(q=quote_plus(clean_query))
    used_browser = _open_browser_url(url, profile=profile, browser=browser)
    return {
        "engine": eng,
        "query": clean_query,
        "url": url,
        "profile": profile,
        "browser": used_browser,
        "opened": True,
    }


def play_youtube(
    query: str,
    profile: str | None = None,
    browser: str | None = None,
) -> dict[str, Any]:
    """Resolve the top YouTube video for query and open its watch URL directly so it auto-plays."""
    clean_query = query.strip()
    if not clean_query:
        used_browser = _open_browser_url("https://www.youtube.com", profile=profile, browser=browser)
        return {"query": "", "url": "https://www.youtube.com", "browser": used_browser, "auto_play": False}

    search_url = f"https://www.youtube.com/results?search_query={quote_plus(clean_query)}"
    watch_url = search_url
    video_id = ""

    try:
        resp = httpx.get(
            search_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
            timeout=6.0,
            follow_redirects=True,
        )
        if resp.status_code == 200:
            match = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', resp.text)
            if match:
                video_id = match.group(1)
                watch_url = f"https://www.youtube.com/watch?v={video_id}&autoplay=1"
    except Exception:
        pass

    used_browser = _open_browser_url(watch_url, profile=profile, browser=browser)
    return {
        "query": clean_query,
        "video_id": video_id or None,
        "url": watch_url,
        "profile": profile,
        "browser": used_browser,
        "auto_play": bool(video_id),
    }
