from __future__ import annotations

import re
from typing import Any

from backend.agent.validator import ActionCall, AgentPlan, MemoryItem
from backend.tools import applications
from backend.tools.applications import resolve_app
from backend.tools.reminders import parse_remind_at

_CAPABILITY_QUESTION_RE = re.compile(
    r"^\s*(?:what\s+(?:functions|tools|commands|things|tasks|features)\s+can\s+you\s+(?:perform|preform|do)"
    r"|what\s+can\s+you\s+do|who\s+are\s+you|how\s+can\s+you\s+help)\b",
    re.IGNORECASE,
)

_TOOL_INTENT_KEYWORDS_RE = re.compile(
    r"\b(?:open|launch|start|close|quit|exit|kill|switch|focus|play|pause|resume|mute|unmute|"
    r"volume|next|previous|skip|search|browse|create|make|write|type|read|list|show|find|"
    r"delete|remove|cancel|select|click|press|tap|send|message|draft|remind|remember|note|"
    r"prefer|preference|favorite|setup|save|copy|paste|screenshot|capture|screen|check|mark|"
    r"folder|file|movie|song|video|whatsapp|gmail|email|spotify|youtube|chrome|brave|edge|"
    r"notepad|profile|time|date|battery|ram|cpu|disk|system|alert|notification|rule|"
    r"yesterday|workspace|my\s+name|i\s+am|reference)\b",
    re.IGNORECASE,
)


_QA_CODE_HINT_RE = re.compile(
    r"\b(?:explain|review|debug|refactor|fix|analyze|analyse|summarize|what\s+does|how\s+does)\b",
    re.IGNORECASE,
)


def is_pure_chat_query(text: str) -> bool:
    """Return True when a prompt is conversational/QA/capabilities and needs live token streaming."""
    cleaned = text.strip()
    if not cleaned:
        return False
    if _CAPABILITY_QUESTION_RE.search(cleaned):
        return True
    # Lengthy multi-line code or pasted snippet with an explain/review question should always stream QA
    if (len(cleaned) > 320 or "\n" in cleaned) and _QA_CODE_HINT_RE.search(cleaned):
        if not re.search(
            r"\b(?:open\s+notepad|create\s+(?:a\s+)?file|create\s+(?:a\s+)?folder|save\s+(?:it\s+)?to|send\s+(?:a\s+)?whatsapp)\b",
            cleaned,
            re.IGNORECASE,
        ):
            return True
    if _TOOL_INTENT_KEYWORDS_RE.search(cleaned):
        return False
    return True


def try_fast_plan(
    user_message: str,
    active_app: str = "",
    last_yt_query: str = "",
    active_folder: str = "",
) -> AgentPlan | None:
    """Handle unambiguous desktop commands deterministically in <5ms, honoring session active_app."""
    text = user_message.strip()
    lower = text.lower()
    actions: list[ActionCall] = []

    # 1. Time / Date / System status queries
    asks_time = bool(re.search(r"\b(what time|current time|time is it|today'?s date|what date)\b", lower))
    asks_sys = bool(re.search(r"\b(battery|ram|memory usage|disk space|system info|system status)\b", lower))
    has_other_verbs = bool(
        re.search(
            r"\b(write|notepad|chrome|brave|edge|vscode|remind|folder|file|create|open|close|explain|summary|type|whatsapp|spotify|youtube)\b",
            lower,
        )
    )
    if (asks_time or asks_sys) and not has_other_verbs:
        if asks_time:
            actions.append(ActionCall(tool="get_current_time", arguments={}))
        if asks_sys:
            actions.append(ActionCall(tool="get_system_info", arguments={}))
        return AgentPlan(intent="execute_task", actions=actions)

    # 1b. If user just searched YouTube and says "play the video", auto-play that video
    if last_yt_query and re.fullmatch(r"(?:please\s+)?play\s+(?:the|that|this)\s+video[.!?]?", lower):
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="play_youtube", arguments={"query": last_yt_query})],
        )

    # 2. System-wide & session-aware media/volume controls
    media_phrases: list[tuple[str, str]] = [
        (r"^(?:pause|resume|stop|play)(?:\s+(?:it|this|that|a|some|the))?\s*(?:music|song|video|media|track|playback)?[.!?]?$", "play_pause"),
        (r"^(?:next|skip)(?:\s+(?:a|the))?\s*(?:song|track|video|music)?[.!?]?$", "next"),
        (r"^(?:previous|prev|back)(?:\s+(?:a|the))?\s*(?:song|track|video|music)?[.!?]?$", "previous"),
        (r"^(?:mute|unmute)(?:\s+(?:volume|audio|sound))?[.!?]?$", "mute"),
        (r"^(?:turn\s+)?(?:volume\s+up|increase\s+volume|louder)[.!?]?$", "volume_up"),
        (r"^(?:turn\s+)?(?:volume\s+down|decrease\s+volume|quieter)[.!?]?$", "volume_down"),
    ]
    for pattern, media_act in media_phrases:
        if re.fullmatch(pattern, lower):
            args: dict[str, Any] = {"action": media_act}
            if active_app in ("youtube", "spotify"):
                args["target_app"] = active_app
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="media_control", arguments=args)],
            )

    # 3. Screenshot, screen reading & UI clicking
    if re.fullmatch(
        r"(?:please\s+)?(?:read|understand|describe|explain|inspect|check|what(?:'s| is)\s+(?:on|in))\s+(?:my\s+|the\s+)?screen(?:\s*(?:right\s+now|please))?\??",
        lower,
    ) or re.fullmatch(
        r"(?:please\s+)?(?:look\s+at|read)\s+(?:my\s+|the\s+)?screen\s+(?:and\s+)?(?:tell\s+me\s+)?(.+)",
        lower,
    ):
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="read_screen", arguments={"question": text})],
        )

    click_match = re.fullmatch(
        r"(?:please\s+)?(?:click|press|tap)(?:\s+on)?\s+(?:the\s+)?(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if click_match and " and " not in lower:
        target_lbl = click_match.group(1).strip()
        hotkey_words = {"enter", "tab", "esc", "escape", "space"}
        if (
            target_lbl.lower() not in hotkey_words
            and target_lbl.lower() not in ("it", "that", "this")
            and not target_lbl.lower().startswith(("ctrl+", "alt+", "shift+"))
        ):
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="click_screen_element", arguments={"label": target_lbl})],
            )
    if re.fullmatch(r"(?:please\s+)?(?:take\s+a\s+|capture\s+)?screenshot[.!?]?", lower):
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="take_screenshot", arguments={})],
        )
    if re.fullmatch(r"(?:read|show|get|what(?:'s| is)\s+in)\s+(?:my\s+)?clipboard\??", lower):
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="get_clipboard", arguments={})],
        )

    # 3b. Open / go to standard Windows folders & subfolders
    go_folder = re.fullmatch(
        r"(?:please\s+)?(?:open|go\s+to|navigate\s+to|show|browse)\s+(?:the\s+|my\s+)?(.+?)\s+(?:folder|directory)[.!?]?",
        text,
        flags=re.IGNORECASE,
    ) or re.fullmatch(
        r"(?:please\s+)?(?:open|go\s+to|navigate\s+to|show|browse)\s+(?:the\s+|my\s+)?(videos|downloads|documents|desktop|pictures|music|screenshots|peter\s+pool\s+screenshots|workspace)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if go_folder and " and " not in lower:
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="open_folder", arguments={"folder": go_folder.group(1).strip()})],
        )

    # 4a. Play local movie/video/audio
    local_from = re.fullmatch(
        r"(?:please\s+)?(?:play|open|watch)\s+(?:the\s+)?(.+?)\s+(?:from|in)\s+(?:the\s+|my\s+)?(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if local_from:
        raw_item = local_from.group(1).strip()
        raw_loc = local_from.group(2).strip()
        loc_clean = re.sub(r"\s+(?:folder|directory)$", "", raw_loc, flags=re.IGNORECASE).strip()
        loc_low = loc_clean.lower()
        web_targets = ("youtube", "spotify", "brave", "chrome", "edge", "whatsapp")
        if not any(w in loc_low for w in web_targets):
            if loc_low in ("vlc", "pc", "computer", "local", "files", "system", "laptop"):
                return AgentPlan(
                    intent="execute_task",
                    actions=[ActionCall(tool="play_local_media", arguments={"query": raw_item, "folder": active_folder})],
                )
            if (
                re.search(r"\b(?:folder|directory)\b", lower)
                or loc_low in ("videos", "video", "movies", "downloads", "download", "documents", "docs", "desktop", "music", "pictures", "workspace")
                or " in " in loc_low
            ):
                return AgentPlan(
                    intent="execute_task",
                    actions=[ActionCall(tool="play_local_media", arguments={"query": raw_item, "folder": loc_clean})],
                )

    local_movie = re.fullmatch(
        r"(?:please\s+)?(?:play|watch)\s+(?:the\s+)?(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if local_movie and " and " not in lower and not re.search(r"\b(?:youtube|spotify|trailer)\b", lower):
        raw_q = local_movie.group(1).strip()
        if re.search(r"\b(?:movie|film|local|locally)\b", lower) or (active_app == "files" and active_folder):
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="play_local_media", arguments={"query": raw_q, "folder": active_folder})],
            )

    # 4. Play explicit YouTube
    yt_match = re.fullmatch(
        r"(?:please\s+)?(?:play|open|watch)\s+(.+?)\s+(?:on|in)\s+youtube[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if yt_match:
        q = re.sub(r"^(?:the|a)\s+video\s+(?:of\s+)?", "", yt_match.group(1).strip(), flags=re.IGNORECASE).strip() or yt_match.group(1).strip()
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="play_youtube", arguments={"query": q})],
        )

    # 5. Play explicit Spotify
    spotify_match = re.fullmatch(
        r"(?:please\s+)?play\s+(.+?)\s+(?:on|in)\s+spotify[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if spotify_match:
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="play_spotify", arguments={"query": spotify_match.group(1).strip()})],
        )

    # 6. Play implicit -> honor session active_app!
    play_generic = re.fullmatch(
        r"(?:please\s+)?(?:play|watch)\s+(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if play_generic and " and " not in lower:
        raw_q = play_generic.group(1).strip()
        clean_q = re.sub(r"\b(video|videos|on youtube|on spotify)\b", "", raw_q, flags=re.IGNORECASE).strip() or raw_q
        if active_app == "youtube" or re.search(r"\bvideo\b", lower):
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="play_youtube", arguments={"query": clean_q})],
            )
        if active_app == "spotify":
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="play_spotify", arguments={"query": clean_q})],
            )
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="play_youtube", arguments={"query": clean_q})],
        )

    # 7. Popular website shortcuts & explicit browser URLs
    site_shortcuts = {
        "youtube": "https://www.youtube.com",
        "gmail": "https://mail.google.com",
        "github": "https://github.com",
        "google": "https://www.google.com",
    }
    in_browser = re.fullmatch(
        r"(?:please\s+)?open\s+(.+?)\s+(?:in|on|using)\s+(brave|chrome|edge)(?:\s+browser)?[.!?]?",
        text,
        flags=re.IGNORECASE,
    ) or re.fullmatch(
        r"(?:please\s+)?open\s+(brave|chrome|edge)(?:\s+browser)?\s+(?:and\s+)?(?:open|go\s+to|visit)\s+(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if in_browser:
        g1, g2 = in_browser.group(1).strip(), in_browser.group(2).strip()
        if g1.lower() in ("brave", "chrome", "edge"):
            target_browser, raw_target = g1.lower(), g2
        else:
            raw_target, target_browser = g1, g2.lower()
        target_url = site_shortcuts.get(raw_target.lower(), raw_target)
        if "." in target_url or target_url.startswith(("http://", "https://")):
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="open_url", arguments={"url": target_url, "browser": target_browser})],
            )

    site_match = re.fullmatch(
        r"(?:please\s+)?open\s+(youtube|gmail|github|google)[.!?]?",
        lower,
    )
    if site_match:
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="open_url", arguments={"url": site_shortcuts[site_match.group(1)]})],
        )

    # 7b. Chrome profile launch & follow-up profile switch
    chrome_with = re.fullmatch(
        r"(?:please\s+)?open\s+chrome\s+(?:with|in|using|profile)\s+(?:profile\s+)?(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if chrome_with:
        prof = chrome_with.group(1).strip()
        try:
            applications.resolve_chrome_profile(prof)
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="open_chrome_profile", arguments={"profile": prof})],
            )
        except ValueError:
            pass

    profile_cmd = re.fullmatch(
        r"(?:please\s+)?(?:(?:open|select|switch\s+to|use)\s+)?(.+?)(?:\s+chrome)?\s+profile[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if profile_cmd:
        prof = re.sub(r"^(?:chrome\s+|the\s+)", "", profile_cmd.group(1).strip(), flags=re.IGNORECASE).strip()
        if prof:
            try:
                applications.resolve_chrome_profile(prof)
                return AgentPlan(
                    intent="execute_task",
                    actions=[ActionCall(tool="open_chrome_profile", arguments={"profile": prof})],
                )
            except ValueError:
                pass

    if active_app == "chrome" and " and " not in lower:
        followup_prof = re.fullmatch(
            r"(?:please\s+)?(?:(?:open|select|use|switch\s+to|choose)\s+)?(.+?)[.!?]?",
            text,
            flags=re.IGNORECASE,
        )
        if followup_prof:
            prof_candidate = followup_prof.group(1).strip()
            if prof_candidate:
                try:
                    applications.resolve_chrome_profile(prof_candidate)
                    return AgentPlan(
                        intent="execute_task",
                        actions=[ActionCall(tool="open_chrome_profile", arguments={"profile": prof_candidate})],
                    )
                except ValueError:
                    pass

    # 8. Send / draft WhatsApp Desktop message
    wa_patterns = (
        r"^(?:please\s+)?(send|draft)\s+(?:a\s+)?whatsapp(?:\s+message)?\s+to\s+(.+?)\s+(?:saying|that|:)\s+(.+)$",
        r"^(?:please\s+)?(send|draft)\s+(?:a\s+)?message\s+to\s+(.+?)\s+(?:saying|that|:)\s+(.+?)\s+(?:in|on)\s+whatsapp[.!?]?$",
        r"^(?:please\s+)?(send|draft)\s+(?:a\s+)?message\s+to\s+(.+?)\s+(?:in|on)\s+whatsapp\s+(?:saying|that|:)\s+(.+)$",
        r"^(?:please\s+)?(message)\s+(.+?)\s+(?:in|on)\s+whatsapp\s+(?:saying|that|:)\s+(.+)$",
    )
    for pat in wa_patterns:
        wa_match = re.match(pat, text, flags=re.IGNORECASE)
        if wa_match:
            verb = wa_match.group(1).lower()
            contact = wa_match.group(2).strip()
            msg_body = wa_match.group(3).strip()
            return AgentPlan(
                intent="execute_task",
                actions=[
                    ActionCall(
                        tool="send_whatsapp_message",
                        arguments={"contact": contact, "message": msg_body, "send": verb != "draft"},
                    )
                ],
            )

    # 8b. Select / Delete WhatsApp message
    wa_select = re.fullmatch(
        r"(?:please\s+)?select\s+(?:the\s+|my\s+)?(?:last\s+)?(?:whatsapp\s+)?message(?:\s+(?:saying|about|matching)\s+[\"']?(.+?)[\"']?)?(?:\s+(?:from|in|with)\s+(.+?))?(?:\s+(?:in|on)\s+whatsapp)?[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if wa_select and ("whatsapp" in lower or active_app == "whatsapp"):
        msg_q = (wa_select.group(1) or "").strip()
        target_contact = re.sub(r"\bwhatsapp\b", "", (wa_select.group(2) or ""), flags=re.IGNORECASE).strip()
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="select_whatsapp_message", arguments={"message_text": msg_q, "contact": target_contact})],
        )

    wa_delete = re.fullmatch(
        r"(?:please\s+)?(?:(confirm)\s+)?delete\s+(?:the\s+|my\s+)?(?:last\s+|latest\s+)?(?:sent\s+)?(?:whatsapp\s+)?message(?:\s+(?:saying|about|matching)\s+[\"']?(.+?)[\"']?)?(?:\s+(?:sent\s+)?(?:to|from|in)\s+(.+?))?(?:\s+for\s+(everyone|me))?(?:\s+(?:in|on)\s+whatsapp)?[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if wa_delete and ("whatsapp" in lower or active_app == "whatsapp"):
        explicit_confirm = bool(wa_delete.group(1))
        msg_q = (wa_delete.group(2) or "").strip()
        raw_contact = re.sub(r"\b(?:on\s+|in\s+)?whatsapp\b", "", (wa_delete.group(3) or ""), flags=re.IGNORECASE).strip()
        scope = (wa_delete.group(4) or "everyone").lower()
        return AgentPlan(
            intent="execute_task",
            actions=[
                ActionCall(
                    tool="delete_whatsapp_message",
                    arguments={
                        "message_text": msg_q,
                        "contact": raw_contact,
                        "for_everyone": scope != "me",
                        "confirmed": explicit_confirm,
                    },
                )
            ],
        )

    # 9. Web search
    search_match = re.fullmatch(
        r"(?:please\s+)?(?:search\s+(?:(google|youtube|github|bing)\s+(?:for\s+)?)?|google\s+)(.+)",
        text,
        flags=re.IGNORECASE,
    )
    if search_match and " and " not in lower:
        explicit_eng = (search_match.group(1) or "").lower()
        engine = explicit_eng or ("youtube" if active_app == "youtube" else "google")
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="web_search", arguments={"query": search_match.group(2).strip(), "engine": engine})],
        )

    # 10. Direct URL
    url_match = re.fullmatch(
        r"(?:please\s+)?open\s+((?:https?://)?[a-z0-9.-]+\.[a-z]{2,}(?:/\S*)?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if url_match and not url_match.group(1).lower().endswith(".exe"):
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="open_url", arguments={"url": url_match.group(1)})],
        )

    # 11. Switch window
    switch_match = re.fullmatch(
        r"(?:please\s+)?(?:switch|focus)\s+(?:to\s+)?(?:window\s+)?(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if switch_match and " and " not in lower:
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="switch_window", arguments={"title": switch_match.group(1).strip()})],
        )

    # 12. List apps
    if re.fullmatch(r"(?:what|which|list|show)\s+apps(?:\s+can\s+you\s+open)?\??", lower):
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="list_known_apps", arguments={})],
        )

    # 13. Open or close ANY built-in or Start Menu discovered app
    open_match = re.fullmatch(
        r"(?:please\s+)?(?:open|launch|start)\s+([a-z0-9\s._+-]+?)(?:\s+app)?[.!?]?",
        lower,
    )
    if open_match and " and " not in lower:
        target = open_match.group(1).strip()
        try:
            resolve_app(target)
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="open_application", arguments={"application": target})],
            )
        except ValueError:
            pass

    close_match = re.fullmatch(
        r"(?:please\s+)?(?:close|quit|exit|kill)\s+([a-z0-9\s._+-]+?)(?:\s+app)?[.!?]?",
        lower,
    )
    if close_match and " and " not in lower:
        target = close_match.group(1).strip()
        try:
            resolve_app(target)
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="close_application", arguments={"application": target})],
            )
        except ValueError:
            pass

    # 14. File Explorer folders / files / reminders / alerts / memory
    folder_loc_first = re.fullmatch(
        r"(?:please\s+)?(?:create|make|new)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:in|on|at|inside|under)\s+(?:the\s+|my\s+)?[\"']?([^\"'\n]{1,80}?)[\"']?\s+(?:called|named)\s+[\"']?([^\"'\n]{1,80})[\"']?[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    folder_located = (
        None
        if folder_loc_first
        else re.fullmatch(
            r"(?:please\s+)?(?:create|make|new)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:called\s+|named\s+)?[\"']?([^\"'\n]{1,80}?)[\"']?\s+(?:in|on|at|inside|under)\s+(?:the\s+|my\s+)?[\"']?([^\"'\n]{1,120})[\"']?[.!?]?",
            text,
            flags=re.IGNORECASE,
        )
    )
    if folder_loc_first and " and " not in lower:
        return AgentPlan(
            intent="execute_task",
            actions=[
                ActionCall(
                    tool="create_folder",
                    arguments={
                        "path": folder_loc_first.group(2).strip(),
                        "location": folder_loc_first.group(1).strip(),
                    },
                )
            ],
        )
    if folder_located and " and " not in lower:
        return AgentPlan(
            intent="execute_task",
            actions=[
                ActionCall(
                    tool="create_folder",
                    arguments={
                        "path": folder_located.group(1).strip(),
                        "location": folder_located.group(2).strip(),
                    },
                )
            ],
        )

    folder_match = re.fullmatch(
        r"(?:please\s+)?(?:create|make|new)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:called\s+|named\s+)?[\"']?([^\"'\n]{1,80})[\"']?[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if folder_match and " and " not in lower:
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="create_folder", arguments={"path": folder_match.group(1).strip()})],
        )

    file_located = re.fullmatch(
        r"(?:please\s+)?(?:create|make|new)\s+(?:a\s+)?(?:new\s+)?(?:text\s+)?file\s+(?:called\s+|named\s+)?[\"']?([^\"'\n]{1,80}?)[\"']?\s+(?:in|on|at|inside|under)\s+(?:the\s+|my\s+)?[\"']?([^\"'\n]{1,120}?)[\"']?(?:\s+(?:saying|with(?:\s+content)?)\s+[\"']?(.+?)[\"']?)?[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if file_located and " and " not in lower:
        f_args: dict[str, str] = {
            "path": file_located.group(1).strip(),
            "location": file_located.group(2).strip(),
        }
        if file_located.group(3):
            f_args["content"] = file_located.group(3).strip()
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="create_file", arguments=f_args)],
        )

    file_unlocated = re.fullmatch(
        r"(?:please\s+)?(?:create|make|new)\s+(?:a\s+)?(?:new\s+)?(?:text\s+)?file\s+(?:called\s+|named\s+)?[\"']?([^\"'\n]{1,80}?)[\"']?(?:\s+(?:saying|with(?:\s+content)?)\s+[\"']?(.+?)[\"']?)?[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if (
        file_unlocated
        and " and " not in lower
        and not re.search(r"\b(?:to\s+\w+|about\s+\w+)\b", file_unlocated.group(1), flags=re.IGNORECASE)
    ):
        f_args = {"path": file_unlocated.group(1).strip()}
        if file_unlocated.group(2):
            f_args["content"] = file_unlocated.group(2).strip()
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="create_file", arguments=f_args)],
        )

    list_dir_match = re.fullmatch(
        r"(?:please\s+)?(?:show|list)\s+(?:my\s+)?files(?:\s+in\s+(?:the\s+|my\s+)?(.+?))?[.!?]?",
        lower,
    )
    if list_dir_match:
        target_dir = (list_dir_match.group(1) or ".").strip()
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="list_files", arguments={"path": target_dir})],
        )

    if re.fullmatch(r"(?:show|list|check|what are)\s+(?:my\s+)?reminders\??", lower):
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="list_reminders", arguments={})],
        )

    if re.fullmatch(
        r"(?:check|show|list|any(?:\s+new)?|what(?:\s+are|\s+did\s+i\s+get)?)\s+(?:my\s+|new\s+|unread\s+)?(?:(whatsapp|gmail)\s+)?(?:alerts|notifications|unread\s+(?:messages|emails))\??"
        r"|(?:any\s+new\s+(whatsapp|gmail)\s+(?:messages|emails|alerts|notifications)\??)",
        lower,
    ):
        src_match = re.search(r"\b(whatsapp|gmail)\b", lower)
        src = src_match.group(1) if src_match else None
        tool_name = "check_alerts_now" if ("check" in lower or "new" in lower) else "list_alerts"
        args = {"source": src} if src else {}
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool=tool_name, arguments=args)],
        )

    if re.fullmatch(r"(?:mark\s+all\s+(?:(whatsapp|gmail)\s+)?alerts\s+(?:as\s+)?read|clear\s+(?:all\s+)?alerts)[.!?]?", lower):
        src_match = re.search(r"\b(whatsapp|gmail)\b", lower)
        args = {"source": src_match.group(1)} if src_match else {}
        return AgentPlan(
            intent="execute_task",
            actions=[ActionCall(tool="mark_alerts_read", arguments=args)],
        )

    mute_rule_match = re.fullmatch(
        r"(?:mute|ignore|silence)\s+(?:(whatsapp|gmail)\s+)?(?:alerts|notifications|emails|messages)?\s*(?:from|about|containing)?\s*(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if mute_rule_match and ("alert" in lower or "notification" in lower or "whatsapp" in lower or "gmail" in lower or "email" in lower):
        src = (mute_rule_match.group(1) or "all").lower()
        pat = re.sub(r"^(?:alerts|notifications|emails|messages)\s*(?:from|about)?\s*", "", mute_rule_match.group(2), flags=re.IGNORECASE).strip()
        if pat:
            return AgentPlan(
                intent="execute_task",
                actions=[
                    ActionCall(
                        tool="add_alert_rule",
                        arguments={"source": src, "rule_type": "mute", "pattern": pat},
                    )
                ],
            )

    vip_rule_match = re.fullmatch(
        r"(?:always\s+alert\s+me|prioritize\s+alerts)\s+(?:for|from|about)\s+(?:(whatsapp|gmail)\s+)?(.+?)[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if vip_rule_match:
        src = (vip_rule_match.group(1) or "all").lower()
        pat = vip_rule_match.group(2).strip()
        if pat:
            return AgentPlan(
                intent="execute_task",
                actions=[
                    ActionCall(
                        tool="add_alert_rule",
                        arguments={"source": src, "rule_type": "vip", "pattern": pat},
                    )
                ],
            )

    mem_match = re.fullmatch(
        r"(?:please\s+)?remember\s+(?:that\s+)?(.{3,200})[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    if mem_match and " and " not in lower:
        fact = mem_match.group(1).strip()
        key = re.sub(r"[^a-z0-9]+", "_", fact.lower()).strip("_")[:48] or "user_note"
        return AgentPlan(
            intent="save_memory",
            reply=f"Got it, I'll remember: {fact}.",
            memory=MemoryItem(category="fact", key=key, value=fact),
        )

    rem_match = re.fullmatch(
        r"(?:please\s+)?remind\s+me\s+(?:to\s+)?(.+?)\s+((?:in\s+\d+\s+\w+)|(?:at\s+.+)|(?:(?:tomorrow|today)(?:\s+.+)?))[.!?]?",
        text,
        flags=re.IGNORECASE,
    )
    rem_when_first = (
        None
        if rem_match
        else re.fullmatch(
            r"(?:please\s+)?remind\s+me\s+((?:in\s+\d+\s+\w+)|(?:at\s+.+?)|(?:(?:tomorrow|today)(?:\s+(?:at\s+)?\S+(?:\s*(?:am|pm))?)?))\s+(?:to|about|for)\s+(.{2,200})[.!?]?",
            text,
            flags=re.IGNORECASE,
        )
    )
    if (rem_match or rem_when_first) and " and " not in lower:
        if rem_match:
            title = rem_match.group(1).strip()
            raw_when = re.sub(r"^at\s+", "", rem_match.group(2).strip(), flags=re.IGNORECASE)
        else:
            assert rem_when_first is not None
            raw_when = re.sub(r"^at\s+", "", rem_when_first.group(1).strip(), flags=re.IGNORECASE)
            title = rem_when_first.group(2).strip()
        try:
            parse_remind_at(raw_when)
            return AgentPlan(
                intent="execute_task",
                actions=[
                    ActionCall(
                        tool="create_reminder",
                        arguments={"title": title, "remind_at": raw_when},
                    )
                ],
            )
        except ValueError:
            pass

    return None
