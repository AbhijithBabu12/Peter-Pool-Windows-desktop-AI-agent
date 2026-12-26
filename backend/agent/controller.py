from __future__ import annotations

import re
from typing import Any, Iterator

from backend.agent.executor import StepResult, ToolExecutor
from backend.agent.multi_agent import MemoryExtractor, ResearcherAgent, WriterAgent
from backend.agent.planner import AgentPlanner
from backend.agent.validator import ActionCall, AgentPlan, MemoryItem
from backend.config import get_settings
from backend.llm.mobile_llm_client import MobileLLM
from backend.llm.model_router import ModelRouter
from backend.memory.conversation import ConversationManager
from backend.memory.long_term import LongTermMemory
from backend.memory.task_memory import TaskMemory
from backend.tools import applications
from backend.tools.applications import resolve_app
from backend.tools.registry import ToolRegistry
from backend.tools.reminders import parse_remind_at
from backend.tools.screen import _sanitize_plain_text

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


def _is_pure_chat_query(text: str) -> bool:
    """Return True when a prompt is conversational/QA/capabilities and needs live token streaming."""
    cleaned = text.strip()
    if not cleaned:
        return False
    if _CAPABILITY_QUESTION_RE.search(cleaned):
        return True
    if _TOOL_INTENT_KEYWORDS_RE.search(cleaned):
        return False
    return True


def _format_step_reply(steps: list[StepResult]) -> str:
    """Format deterministic, accurate natural-language replies from tool outputs."""
    parts: list[str] = []
    for step in steps:
        out = step.output if isinstance(step.output, dict) else {"result": step.output}
        if step.status == "blocked":
            parts.append(f"Blocked {step.tool}: {out.get('error', 'permission denied')}")
            continue
        if step.status == "error":
            parts.append(f"Failed {step.tool}: {out.get('error', 'execution error')}")
            continue

        if step.tool == "get_current_time":
            parts.append(f"It is {out.get('time')} on {out.get('weekday')}, {out.get('date')}.")
        elif step.tool == "get_system_info":
            bits = []
            if "battery_percent" in out:
                plugged = " (charging)" if out.get("power_plugged") else ""
                bits.append(f"battery is {out['battery_percent']}%{plugged}")
            if "ram_used_percent" in out:
                bits.append(
                    f"RAM is {out['ram_used_percent']}% used ({out.get('ram_available_gb')} GB free)"
                )
            if "disk_free_gb" in out:
                bits.append(f"{out['disk_free_gb']} GB disk free")
            parts.append("System status: " + ", ".join(bits) + "." if bits else "Checked system info.")
        elif step.tool == "open_application":
            prof = out.get("profile_name")
            if prof:
                parts.append(f"Opened {out.get('application', 'Google Chrome')} (profile: {prof}).")
            else:
                parts.append(f"Opened {out.get('application', 'application')}.")
        elif step.tool == "open_chrome_profile":
            prof = out.get("profile_name") or out.get("profile_directory") or "profile"
            parts.append(f"Opened Chrome profile '{prof}'.")
        elif step.tool == "close_application":
            app_name = out.get("application", "application")
            parts.append(
                f"Closed {app_name}." if out.get("closed") else f"{app_name} was not running."
            )
        elif step.tool == "type_text":
            parts.append(f"Typed {out.get('typed_chars', 0)} characters.")
        elif step.tool == "press_hotkey":
            parts.append(f"Pressed {out.get('hotkey')}.")
        elif step.tool == "create_folder":
            parts.append(f"Created folder {out.get('path')}.")
        elif step.tool == "open_folder":
            parts.append(f"Opened folder {out.get('path')}.")
        elif step.tool == "play_local_media":
            parts.append(f"Playing '{out.get('file')}' from {out.get('folder')} ({out.get('player', 'player')}).")
        elif step.tool in ("create_file", "write_file"):
            parts.append(f"Saved {out.get('path')} ({out.get('bytes_written', 0)} bytes).")
        elif step.tool == "read_file":
            parts.append(f"Contents of {out.get('path')}:\n{out.get('content', '')}")
        elif step.tool == "list_files":
            entries = out.get("entries", [])
            names = ", ".join(e["name"] for e in entries[:15]) or "(empty)"
            parts.append(f"Files in {out.get('path')}: {names}")
        elif step.tool == "search_files":
            matches = out.get("matches", [])
            if not matches:
                parts.append(f"No files matched '{out.get('query')}'.")
            else:
                lines = [f"- {m['name']} ({m['path']})" for m in matches[:8]]
                parts.append("Matches:\n" + "\n".join(lines))
        elif step.tool == "create_reminder":
            parts.append(f"Reminder set: '{out.get('title')}' for {out.get('remind_at')}.")
        elif step.tool == "list_reminders":
            items = out.get("reminders", [])
            if not items:
                parts.append("You have no reminders.")
            else:
                lines = [f"- {r['title']} ({r['remind_at']}, {r['status']})" for r in items[:8]]
                parts.append("Reminders:\n" + "\n".join(lines))
        elif step.tool == "cancel_reminder":
            parts.append(
                f"Cancelled reminder #{out.get('id')}."
                if out.get("cancelled")
                else f"No pending reminder #{out.get('id')} found."
            )
        elif step.tool == "list_alerts":
            items = out.get("alerts", [])
            if not items:
                src = out.get("source", "all")
                parts.append(
                    "No unread WhatsApp or Gmail alerts."
                    if src == "all"
                    else f"No unread {src} alerts."
                )
            else:
                lines = [
                    f"- [{a['source'].upper()}] {a.get('sender') or a['source']}: {a['title']}"
                    for a in items[:6]
                ]
                parts.append(f"Unread alerts ({len(items)}):\n" + "\n".join(lines))
        elif step.tool == "check_alerts_now":
            items = out.get("alerts", [])
            new_cnt = int(out.get("new_count") or 0)
            if not items:
                parts.append("Checked WhatsApp & Gmail — no unread alerts right now.")
            else:
                lines = [
                    f"- [{a['source'].upper()}] {a.get('sender') or a['source']}: {a['title']}"
                    for a in items[:6]
                ]
                prefix = f"Found {new_cnt} new alert(s). " if new_cnt else ""
                parts.append(f"{prefix}Unread alerts ({len(items)}):\n" + "\n".join(lines))
        elif step.tool == "add_alert_rule":
            rule = out.get("rule", {})
            parts.append(
                f"Saved {rule.get('rule_type')} rule for {rule.get('source')}: '{rule.get('pattern')}'."
            )
        elif step.tool == "mark_alerts_read":
            parts.append(f"Marked {out.get('marked_read', 0)} alert(s) as read.")
        elif step.tool == "list_known_apps":
            builtin = out.get("builtin", [])
            start_menu = out.get("start_menu", [])
            parts.append(
                f"Available apps ({len(builtin)} built-in, {len(start_menu)} Start Menu): "
                + ", ".join((builtin + start_menu)[:18])
            )
        elif step.tool == "open_url":
            browser_label = out.get("browser") or "browser"
            parts.append(f"Opened {out.get('url')} in {browser_label}.")
        elif step.tool == "web_search":
            parts.append(f"Searched {out.get('engine')} for '{out.get('query')}'.")
        elif step.tool == "play_youtube":
            if out.get("auto_play"):
                parts.append(f"Playing '{out.get('query')}' on YouTube ({out.get('url')}).")
            else:
                parts.append(f"Opened YouTube for '{out.get('query')}'.")
        elif step.tool == "media_control":
            parts.append(f"Media control: {out.get('action')} ({out.get('method', 'ok')}).")
        elif step.tool == "play_spotify":
            q = out.get("query")
            if q:
                parts.append(
                    f"Playing '{q}' on Spotify."
                    if out.get("auto_play")
                    else f"Opened Spotify search for '{q}'."
                )
            else:
                parts.append("Toggled Spotify playback.")
        elif step.tool == "send_whatsapp_message":
            verb = "Sent" if out.get("sent") else "Drafted"
            parts.append(f"{verb} WhatsApp message to {out.get('contact')}.")
        elif step.tool == "select_whatsapp_message":
            parts.append(f"Selected WhatsApp message: {out.get('message', '')[:100]}")
        elif step.tool == "delete_whatsapp_message":
            parts.append(f"Deleted WhatsApp message ({out.get('scope', 'deleted')}): {out.get('message', '')[:100]}")
        elif step.tool == "switch_window":
            parts.append(
                f"Switched to '{out.get('title')}'."
                if out.get("focused")
                else f"No open window matched '{out.get('title')}'."
            )
        elif step.tool == "take_screenshot":
            parts.append(f"Saved screenshot to {out.get('path')} ({out.get('width')}x{out.get('height')}).")
        elif step.tool == "read_screen":
            parts.append(str(out.get("summary") or "Read active screen."))
        elif step.tool == "click_screen_element":
            parts.append(f"Clicked '{out.get('clicked')}' in {out.get('window_title') or 'active window'}.")
        elif step.tool == "get_clipboard":
            txt = out.get("text", "")
            parts.append(f"Clipboard ({out.get('length', 0)} chars): {txt}" if txt else "Clipboard is empty.")
        elif step.tool == "set_clipboard":
            parts.append(f"Copied {out.get('copied_chars', 0)} characters to clipboard.")
        else:
            parts.append(f"Completed {step.tool}.")

    return " ".join(parts) if all("\n" not in p for p in parts) else "\n".join(parts)


class _SmartPlannerAdapter:
    """Routes planner completions through ModelRouter's 'smart' tier (falls back to Note 9)."""

    def __init__(self, router: ModelRouter) -> None:
        self.router = router
        self.last_model_used: str = ""

    def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 240,
        temperature: float = 0.1,
        json_mode: bool = False,
    ) -> str:
        text, used = self.router.complete_with_meta(
            tier="smart",
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
        )
        self.last_model_used = used
        return text


class AgentController:
    """Multi-agent orchestrator with deterministic fast-paths, Researcher, Planner, Writer, and Executor."""

    def __init__(
        self,
        llm: MobileLLM,
        conversations: ConversationManager,
        long_term_memory: LongTermMemory,
        task_memory: TaskMemory,
        registry: ToolRegistry,
        router: ModelRouter | None = None,
    ) -> None:
        self.llm = llm
        self.router = router or ModelRouter(local_llm=llm)
        self.conversations = conversations
        self.long_term_memory = long_term_memory
        self.task_memory = task_memory
        self.registry = registry
        self.researcher = ResearcherAgent(long_term_memory=long_term_memory)
        self._planner_adapter = _SmartPlannerAdapter(self.router)
        self.planner = AgentPlanner(llm=self._planner_adapter, registry=registry)
        self.writer = WriterAgent(router=self.router)
        self.executor = ToolExecutor(registry=registry, task_memory=task_memory)
        self.memory_extractor = MemoryExtractor(router=self.router, long_term_memory=long_term_memory)
        self._last_youtube_queries: dict[int, str] = {}
        self._active_chrome_profiles: dict[int, str] = {}
        self._active_browsers: dict[int, str] = {}
        self._active_folders: dict[int, str] = {}
        self._active_screen_windows: dict[int, str] = {}
        self._pending_confirmations: dict[int, ActionCall] = {}

    def _refine_media_query(self, query: str, platform: str) -> str:
        """Use Smart LLM (Groq/Gemini) to fix phonetic/misspelled song or video titles when available."""
        clean = query.strip()
        if not clean or not self.router.smart_enabled:
            return clean
        try:
            raw, _ = self.router.complete_with_meta(
                tier="smart",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            f"You normalize {platform} song/video search queries. "
                            "If the query has a spelling mistake or phonetic spelling of a well-known song/video "
                            "(e.g. 'binding nights' -> 'Blinding Lights', 'unne kanathe' -> 'Unnai Kaanadhu Naan'), "
                            "return the canonical title. Otherwise return it unchanged. "
                            'Return ONLY JSON: {"query":"..."}'
                        ),
                    },
                    {"role": "user", "content": clean},
                ],
                max_tokens=48,
                temperature=0.0,
                json_mode=True,
            )
            import json

            parsed = json.loads(raw)
            candidate = str(parsed.get("query") or "").strip()
            if candidate and len(candidate) <= 120:
                return candidate
        except Exception:
            pass
        return clean

    def _infer_active_app(self, steps: list[StepResult]) -> str | None:
        """Detect which app/platform was used in this turn so follow-ups stay in context."""
        inferred: str | None = None
        for step in steps:
            if step.status != "success":
                continue
            out = step.output if isinstance(step.output, dict) else {}
            if step.tool in ("play_youtube",):
                inferred = "youtube"
            elif step.tool == "web_search" and str(step.arguments.get("engine", "")).lower() == "youtube":
                inferred = "youtube"
            elif step.tool == "open_url" and "youtube.com" in str(out.get("url", "")).lower():
                inferred = "youtube"
            elif step.tool == "play_spotify":
                inferred = "spotify"
            elif step.tool in ("open_folder", "play_local_media"):
                inferred = "files"
            elif step.tool in ("send_whatsapp_message", "select_whatsapp_message", "delete_whatsapp_message"):
                inferred = "whatsapp"
            elif step.tool == "open_chrome_profile":
                inferred = "chrome"
            elif step.tool == "open_application":
                app_name = str(step.arguments.get("application", "")).strip().lower()
                if app_name:
                    if "chrome" in app_name:
                        inferred = "chrome"
                    elif "brave" in app_name:
                        inferred = "brave"
                    elif "edge" in app_name:
                        inferred = "edge"
                    else:
                        inferred = app_name
            elif step.tool == "type_text" and step.arguments.get("target_window"):
                inferred = str(step.arguments["target_window"]).strip().lower()
        return inferred

    def _try_fast_plan(
        self,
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
            re.search(r"\b(write|notepad|chrome|brave|edge|vscode|remind|folder|file|create|open|close|explain|summary|type|whatsapp|spotify|youtube)\b", lower)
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

        # 3b. Open / go to standard Windows folders & subfolders ("go to videos folder", "open downloads")
        go_folder = re.fullmatch(
            r"(?:please\s+)?(?:open|go\s+to|navigate\s+to|show|browse)\s+(?:the\s+|my\s+)?(.+?)\s+(?:folder|directory)[.!?]?",
            text,
            flags=re.IGNORECASE,
        ) or re.fullmatch(
            r"(?:please\s+)?(?:open|go\s+to|navigate\s+to|show|browse)\s+(?:the\s+|my\s+)?(videos|downloads|documents|desktop|pictures|music|workspace)[.!?]?",
            text,
            flags=re.IGNORECASE,
        )
        if go_folder and " and " not in lower:
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="open_folder", arguments={"folder": go_folder.group(1).strip()})],
            )

        # 4a. Play local movie/video/audio ("play hail mary movie from the videos folder", "play <file> from downloads")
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

        # 4. Play explicit YouTube ("play <query> on/in youtube")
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

        # 5. Play explicit Spotify ("play <query> on/in spotify")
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

        # 6. Play implicit ("play tanmay bhat video" / "play blinding lights") -> honor session active_app!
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

        # 7. Popular website shortcuts ("open youtube", "open github", "open gmail") & explicit browser URLs ("open youtube.com in brave")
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

        # 7b. Chrome profile launch ("open chrome with <profile>", "open chrome profile <p>", or follow-up "<profile>" when active_app=='chrome')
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

        # 9. Web search ("search youtube for ...", "search <query>")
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

        # 7. Open URL ("open https://...", "open github.com")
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

        # 8. Switch window ("switch to vscode")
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

        # 9. List installed/allowed apps
        if re.fullmatch(r"(?:what|which|list|show)\s+apps(?:\s+can\s+you\s+open)?\??", lower):
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="list_known_apps", arguments={})],
            )

        # 10. Open or close ANY built-in or Start Menu discovered app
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

        # 11. Pure "create folder <name>"
        folder_match = re.fullmatch(
            r"(?:please\s+)?(?:create|make|new)\s+(?:a\s+)?folder\s+(?:called\s+|named\s+)?[\"']?([^\"'\n]{1,80})[\"']?[.!?]?",
            text,
            flags=re.IGNORECASE,
        )
        if folder_match and " and " not in lower:
            return AgentPlan(
                intent="execute_task",
                actions=[ActionCall(tool="create_folder", arguments={"path": folder_match.group(1).strip()})],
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

    def run_stream(
        self,
        user_message: str,
        conversation_id: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Run the multi-agent pipeline and yield live stage, step, and final result events."""
        settings = get_settings()
        conv_id = self.conversations.ensure_conversation(
            conversation_id=conversation_id,
            title_hint=user_message,
        )
        recent_history = self.conversations.get_recent_messages(
            conv_id,
            limit=settings.history_window,
        )
        active_app = self.conversations.get_active_app(conv_id)
        self.conversations.add_message(conv_id, "user", user_message)

        lower_msg = user_message.strip().lower()
        pending_action = self._pending_confirmations.get(conv_id)
        fast_plan: AgentPlan | None = None
        context_text = "None."
        model_used = "local · fast-path"

        if pending_action is not None:
            if lower_msg in ("yes", "yes please", "confirm", "yes delete", "delete it", "ok", "okay", "do it", "proceed"):
                self._pending_confirmations.pop(conv_id, None)
                plan = AgentPlan(intent="execute_task", actions=[pending_action])
                yield {"type": "stage", "agent": "triage", "message": "Confirmed pending action."}
            elif lower_msg in ("no", "cancel", "stop", "nevermind", "nope", "dont", "don't"):
                self._pending_confirmations.pop(conv_id, None)
                plan = AgentPlan(intent="chat", reply="Cancelled pending WhatsApp message deletion.")
            else:
                self._pending_confirmations.pop(conv_id, None)
                pending_action = None

        if pending_action is None:
            yield {"type": "stage", "agent": "triage", "message": "Checking fast-path rules..."}
            fast_plan = self._try_fast_plan(
                user_message,
                active_app=active_app,
                last_yt_query=self._last_youtube_queries.get(conv_id, ""),
                active_folder=self._active_folders.get(conv_id, ""),
            )

            if fast_plan is not None:
                if self.router.smart_enabled:
                    for act in fast_plan.actions:
                        if act.tool in ("play_spotify", "play_youtube") and isinstance(act.arguments.get("query"), str):
                            raw_q = act.arguments["query"].strip()
                            if raw_q:
                                plat = "Spotify" if act.tool == "play_spotify" else "YouTube"
                                act.arguments["query"] = self._refine_media_query(raw_q, plat)
                plan = fast_plan
                yield {"type": "stage", "agent": "triage", "message": "Matched instant local command."}
            elif _is_pure_chat_query(user_message):
                yield {"type": "stage", "agent": "researcher", "message": "Checking memories..."}
                memories_summary = self.long_term_memory.format_for_prompt(limit=8)
                tier_label = (
                    f"{self.router.status()['provider']} · {self.router.smart_model}"
                    if self.router.smart_enabled
                    else "Note 9 (Qwen 1.5B)"
                )
                yield {"type": "stage", "agent": "responder", "message": f"Streaming via {tier_label}..."}
                tools_summary = ", ".join(self.registry.list_names())
                chat_messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are Peter Pool, a fast, helpful Windows desktop AI assistant. "
                            "Reply directly in clean plain text. NEVER use Markdown formatting "
                            "(no **bold**, no __underline__, no backticks `, no # headers). "
                            "Use simple '-' bullets or plain line breaks.\n"
                            f"Built-in desktop tools ({len(self.registry.list_names())}): {tools_summary}\n"
                            f"Saved user context:\n{memories_summary}"
                        ),
                    },
                    *recent_history,
                    {"role": "user", "content": user_message},
                ]
                raw_chunks: list[str] = []
                tail_hold = ""
                for delta, used_label in self.router.stream_with_meta(
                    tier="smart",
                    messages=chat_messages,
                    max_tokens=650,
                    temperature=0.45,
                ):
                    model_used = used_label
                    raw_chunks.append(delta)
                    if len(raw_chunks) == 1 and delta.lstrip().startswith("{") and '"reply"' in delta:
                        continue
                    combined = tail_hold + delta
                    trail_match = re.search(r"[*`_]+$", combined)
                    if trail_match:
                        tail_hold = trail_match.group(0)
                        combined = combined[: trail_match.start()]
                    else:
                        tail_hold = ""
                    clean_delta = combined.replace("**", "").replace("__", "").replace("`", "")
                    if clean_delta:
                        yield {"type": "token", "delta": clean_delta, "model_used": model_used}
                if tail_hold:
                    clean_tail = tail_hold.replace("**", "").replace("__", "").replace("`", "")
                    if clean_tail:
                        yield {"type": "token", "delta": clean_tail, "model_used": model_used}

                raw_full = "".join(raw_chunks).strip()
                # If a test fake returned scripted JSON, unwrap "reply" transparently
                if raw_full.startswith("{") and '"reply"' in raw_full:
                    try:
                        from backend.agent.validator import extract_json_object

                        parsed = extract_json_object(raw_full)
                        if isinstance(parsed.get("reply"), str) and parsed["reply"].strip():
                            raw_full = parsed["reply"]
                    except Exception:
                        pass
                clean_reply = _sanitize_plain_text(raw_full) or "Done."
                self.conversations.add_message(conv_id, "assistant", clean_reply)
                self.memory_extractor.extract_async(user_message)
                yield {
                    "type": "done",
                    "result": {
                        "conversation_id": conv_id,
                        "task_id": None,
                        "intent": "chat",
                        "model_mode": "hybrid" if self.router.smart_enabled else "local_only",
                        "model_used": model_used,
                        "active_app": active_app,
                        "actions": [],
                        "steps": [],
                        "saved_memory": None,
                        "reply": clean_reply,
                    },
                }
                return
            else:
                yield {"type": "stage", "agent": "researcher", "message": "Searching memories & workspace files..."}
                findings = self.researcher.gather(user_message)
                context_text = self.researcher.format_context(findings)

                tier_label = (
                    f"{self.router.status()['provider']} · {self.router.smart_model}"
                    if self.router.smart_enabled
                    else "Note 9 (Qwen 1.5B)"
                )
                yield {"type": "stage", "agent": "planner", "message": f"Planning via {tier_label}..."}
                plan = self.planner.plan(
                    user_message=user_message,
                    recent_history=recent_history,
                    memories_text=context_text,
                    active_app=active_app,
                )
                model_used = self._planner_adapter.last_model_used or tier_label

        # Confirmation gate for destructive WhatsApp deletion unless user explicitly confirmed
        for act in plan.actions:
            if act.tool == "delete_whatsapp_message" and not act.arguments.get("confirmed"):
                confirmed_args = dict(act.arguments)
                confirmed_args["confirmed"] = True
                self._pending_confirmations[conv_id] = ActionCall(
                    tool="delete_whatsapp_message",
                    arguments=confirmed_args,
                )
                scope_label = "Delete for everyone" if confirmed_args.get("for_everyone", True) else "Delete for me"
                target_desc = f" matching '{confirmed_args['message_text']}'" if confirmed_args.get("message_text") else ""
                plan = AgentPlan(
                    intent="clarify",
                    reply=f"Confirm: run '{scope_label}' on your outgoing WhatsApp message{target_desc}? Reply 'yes' or 'confirm' to proceed.",
                )
                break

        saved_memory: dict[str, Any] | None = None
        if (
            plan.intent == "save_memory"
            and plan.memory is not None
            and plan.memory.key.strip()
            and plan.memory.value.strip()
            and plan.memory.key.strip().lower() not in ("last_action", "last_command", "current_action", "action")
        ):
            saved_memory = self.long_term_memory.save(
                category=plan.memory.category,
                key=plan.memory.key,
                value=plan.memory.value,
            )

        steps: list[StepResult] = []
        task_id: int | None = None
        all_ok = True
        if plan.actions:
            active_chrome_prof = self._active_chrome_profiles.get(conv_id, "")
            active_browser = self._active_browsers.get(conv_id, "")
            enriched_actions: list[ActionCall] = []
            for action in plan.actions:
                act_to_run = action
                if act_to_run.tool in ("open_url", "web_search", "play_youtube"):
                    new_args = dict(act_to_run.arguments)
                    changed = False
                    if active_chrome_prof and not new_args.get("profile") and not new_args.get("browser"):
                        new_args["profile"] = active_chrome_prof
                        changed = True
                    elif active_browser and not new_args.get("browser") and not new_args.get("profile"):
                        new_args["browser"] = active_browser
                        changed = True
                    if changed:
                        act_to_run = ActionCall(tool=act_to_run.tool, arguments=new_args)
                elif (
                    act_to_run.tool == "click_screen_element"
                    and not act_to_run.arguments.get("window_title")
                    and self._active_screen_windows.get(conv_id)
                ):
                    new_args = dict(act_to_run.arguments)
                    new_args["window_title"] = self._active_screen_windows[conv_id]
                    act_to_run = ActionCall(tool=act_to_run.tool, arguments=new_args)

                if self.writer.should_compose(user_message, act_to_run):
                    yield {"type": "stage", "agent": "writer", "message": f"Composing content for {act_to_run.tool}..."}
                    enriched_actions.append(
                        self.writer.compose_for_action(user_message, act_to_run, context_text)
                    )
                else:
                    enriched_actions.append(act_to_run)

            task_id = self.task_memory.create_task(conv_id, user_message)
            yield {"type": "stage", "agent": "executor", "message": f"Executing {len(enriched_actions)} tool(s)..."}
            steps = self.executor.execute_actions(
                actions=enriched_actions,
                task_id=task_id,
                conversation_id=conv_id,
            )
            for s in steps:
                yield {"type": "step", "step": s.to_dict()}

            all_ok = all(s.status == "success" for s in steps)
            reply = _format_step_reply(steps)
            self.task_memory.finish_task(
                task_id=task_id,
                status="completed" if all_ok else "failed",
                result_summary=reply,
            )
            new_active_app = self._infer_active_app(steps)
            if new_active_app:
                self.conversations.set_active_app(conv_id, new_active_app)
                active_app = new_active_app
            for s in steps:
                out = s.output if isinstance(s.output, dict) else {}
                if s.status == "success" and s.tool in ("open_chrome_profile", "open_application") and out.get("profile_directory"):
                    self._active_chrome_profiles[conv_id] = str(out["profile_directory"])
                    self._active_browsers.pop(conv_id, None)
                elif s.status == "success" and s.tool == "open_application":
                    canon = str(out.get("application", "")).strip().lower()
                    if "brave" in canon:
                        self._active_browsers[conv_id] = "brave"
                        self._active_chrome_profiles.pop(conv_id, None)
                    elif "edge" in canon:
                        self._active_browsers[conv_id] = "edge"
                        self._active_chrome_profiles.pop(conv_id, None)
                    elif "chrome" in canon:
                        self._active_browsers.pop(conv_id, None)
                elif s.status == "success" and s.tool == "open_folder" and out.get("path"):
                    self._active_folders[conv_id] = str(out["path"])
                elif s.status == "success" and s.tool in ("read_screen", "click_screen_element") and out.get("window_title"):
                    self._active_screen_windows[conv_id] = str(out["window_title"])
                elif s.status == "success" and out.get("browser"):
                    b_low = str(out["browser"]).lower()
                    if "brave" in b_low:
                        self._active_browsers[conv_id] = "brave"
                    elif "edge" in b_low:
                        self._active_browsers[conv_id] = "edge"
                if s.tool == "web_search" and str(s.arguments.get("engine", "")).lower() == "youtube":
                    self._last_youtube_queries[conv_id] = str(s.arguments.get("query", "")).strip()
                elif s.tool == "play_youtube":
                    self._last_youtube_queries.pop(conv_id, None)
            final_actions = enriched_actions
        else:
            final_actions = []
            reply = _sanitize_plain_text(
                plan.reply.strip()
                or (
                    f"Saved memory: {saved_memory['key']} = {saved_memory['value']}."
                    if saved_memory
                    else "Done."
                )
            )

        reply = _sanitize_plain_text(reply) or "Done."
        self.conversations.add_message(conv_id, "assistant", reply)

        if fast_plan is None and saved_memory is None and all_ok and not plan.actions:
            self.memory_extractor.extract_async(user_message)

        yield {
            "type": "done",
            "result": {
                "conversation_id": conv_id,
                "task_id": task_id,
                "intent": plan.intent,
                "model_mode": "hybrid" if self.router.smart_enabled else "local_only",
                "model_used": model_used,
                "active_app": active_app,
                "actions": [a.model_dump() for a in final_actions],
                "steps": [s.to_dict() for s in steps],
                "saved_memory": saved_memory,
                "reply": reply,
            },
        }

    def run(
        self,
        user_message: str,
        conversation_id: int | None = None,
    ) -> dict[str, Any]:
        final_result: dict[str, Any] = {}
        for event in self.run_stream(user_message=user_message, conversation_id=conversation_id):
            if event.get("type") == "done":
                final_result = event["result"]
        return final_result
