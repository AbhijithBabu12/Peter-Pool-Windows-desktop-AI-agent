from __future__ import annotations

from datetime import datetime
import re
from typing import Any, Protocol

from backend.agent.validator import ActionCall, AgentPlan, MemoryItem, validate_plan
from backend.tools import applications
from backend.tools.registry import ToolRegistry

_INSPECT_TOOLS = frozenset({
    "read_screen",
    "list_files",
    "search_files",
    "read_file",
    "list_alerts",
    "check_alerts_now",
})

_FOLLOWUP_VERB_RE = re.compile(
    r"\b(?:and\s+)?(?:press|click|tap|open|play|send|reply|delete|select|summarize|write|then)\b",
    re.IGNORECASE,
)


class PlannerModel(Protocol):
    def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 240,
        temperature: float = 0.1,
        json_mode: bool = False,
    ) -> str: ...


NATIVE_PLANNER_SYSTEM_TEMPLATE = """You are Peter Pool, a Windows desktop AI assistant. Use the provided tools when an action is needed, or reply concisely in clean plain text (never Markdown **, __, or backticks).
Now: {now_iso}
Active session app: {active_app}
Chrome profiles: {chrome_profiles}
Rules:
- Call tools directly for apps, files, typing, reminders, alerts, media, screen reading, UI clicking, and system info.
- Continue in active session app if the user omits the app name; honor Chrome profiles when naming one.
- Correct typos or phonetic spellings in song/video titles when confident.
- For send_whatsapp_message, NEVER invent a message body; ask the user to clarify if missing.
- Never pass confirmed=True to delete_whatsapp_message unless the user already confirmed deletion.
- Use open_folder for folders and play_local_media (not play_youtube) for local movies/videos.
- Never default create_folder or create_file to the Peter Pool directory; pass explicit location (Desktop, Downloads, Documents, Videos, Pictures, or path), or omit location and ask where in File Explorer to create it if the user didn't specify.
- Save durable user facts/preferences with save_memory (never transient actions).

Context & Memories:
{memories}"""

PLANNER_SYSTEM_TEMPLATE = """Desktop planner. Output ONE JSON object only.
Now: {now_iso}
Active session app: {active_app}
Chrome profiles: {chrome_profiles}
Rules:
- "execute_task": run tools in "actions" (required for apps, files, typing, reminders, time, system info). Continue in active session app if user omits app name.
- When user wants a Chrome profile (or names one after opening Chrome, e.g. "open Mclovin", "Work"), use open_chrome_profile(profile=...) or open_application(application="chrome", profile=...).
- Correct typos or phonetic spellings in song, video, artist, and search queries to the real well-known title when confident (e.g. "binding nights" -> "Blinding Lights", "unne kanathe" -> "Unnai Kaanadhu Naan", "vathi comming" -> "Vaathi Coming").
- For send_whatsapp_message, NEVER invent a message body if the user did not specify what to write; use "clarify" to ask what message to send.
- To read or understand what is visible on screen, use read_screen(question=...). To press/click a button, tab, top-bar link, or element shown on screen (including follow-ups like "press it"), use click_screen_element(label=...). Never call delete_whatsapp_message with confirmed=True unless the user already confirmed deletion.
- If you must inspect output first (e.g. read_screen, search_files, list_files) before choosing the follow-up action in the same request, set "followup": true and run only the inspection step first.
- For opening folders (e.g. "videos", "downloads", "desktop", "screenshots") use open_folder(folder=...). For create_folder and create_file, NEVER default to the Peter Pool directory: pass location=... when the user named a File Explorer folder/path, or use "clarify" to ask where to create it if they did not say where. For playing local movies/videos from disk/folders, use play_local_media(query=..., folder=...), NOT play_youtube.
- For checking incoming WhatsApp or Gmail alerts use list_alerts/check_alerts_now; to mute or prioritize senders/keywords use add_alert_rule.
- Never attach transient "memory" like last_action during execute_task.
- "save_memory": save preference/project/fact in "memory" + short "reply".
- "chat": reply directly in "reply" when no tool fits. Use clean plain text (never Markdown **, __, or backticks).
- "clarify": ask for missing info in "reply".

Schema: {{"intent":"chat|execute_task|save_memory|clarify","reply":"","actions":[{{"tool":"","arguments":{{}}}}],"memory":{{"category":"fact","key":"","value":""}},"followup":false}}

Tools:
{tools}

Context & Memories:
{memories}"""


class AgentPlanner:
    """Translates natural language into a validated AgentPlan using native cloud tool calling or local JSON mode."""

    def __init__(self, llm: PlannerModel, registry: ToolRegistry) -> None:
        self.llm = llm
        self.registry = registry

    def build_messages(
        self,
        user_message: str,
        recent_history: list[dict[str, str]],
        memories_text: str,
        active_app: str = "",
        native_tools: bool = False,
    ) -> list[dict[str, str]]:
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        profiles = applications.list_chrome_profiles()
        profiles_text = (
            ", ".join(p["name"] or p["directory"] for p in profiles)
            if profiles
            else "none"
        )
        if native_tools:
            system_prompt = NATIVE_PLANNER_SYSTEM_TEMPLATE.format(
                now_iso=now_iso,
                active_app=active_app or "none",
                chrome_profiles=profiles_text,
                memories=memories_text,
            )
        else:
            system_prompt = PLANNER_SYSTEM_TEMPLATE.format(
                now_iso=now_iso,
                active_app=active_app or "none",
                chrome_profiles=profiles_text,
                tools=self.registry.format_for_prompt(),
                memories=memories_text,
            )
        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        messages.extend(recent_history)
        messages.append({"role": "user", "content": user_message})
        return messages

    def _plan_native(
        self,
        user_message: str,
        recent_history: list[dict[str, str]],
        memories_text: str,
        active_app: str,
    ) -> AgentPlan | None:
        checker = getattr(self.llm, "supports_native_tools", None)
        caller = getattr(self.llm, "complete_with_tools", None)
        if not callable(checker) or not callable(caller) or not checker():
            return None

        messages = self.build_messages(
            user_message,
            recent_history,
            memories_text,
            active_app=active_app,
            native_tools=True,
        )
        res = caller(
            messages=messages,
            tools=self.registry.to_openai_tools(include_memory_tool=True),
            max_tokens=420,
            temperature=0.1,
        )
        if not isinstance(res, dict):
            return None

        content = str(res.get("content") or "").strip()
        raw_calls: list[dict[str, Any]] = list(res.get("tool_calls") or [])
        actions: list[ActionCall] = []
        memory_item: MemoryItem | None = None

        for tc in raw_calls:
            name = str(tc.get("name") or "").strip()
            args = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
            if name == "save_memory":
                key = str(args.get("key") or "").strip()
                val = str(args.get("value") or "").strip()
                cat = str(args.get("category") or "fact").strip() or "fact"
                if key and val:
                    memory_item = MemoryItem(category=cat, key=key, value=val)
            elif self.registry.has_tool(name):
                actions.append(ActionCall(tool=name, arguments=dict(args)))

        if actions:
            first_round = "[Observed tool results]" not in user_message
            all_inspect = all(a.tool in _INSPECT_TOOLS for a in actions)
            wants_chain = bool(_FOLLOWUP_VERB_RE.search(user_message))
            return AgentPlan(
                intent="execute_task",
                reply=content,
                actions=actions[:6],
                memory=memory_item,
                followup=first_round and all_inspect and wants_chain,
            )

        if memory_item is not None:
            return AgentPlan(
                intent="save_memory",
                reply=content or f"Got it, I'll remember: {memory_item.value}.",
                memory=memory_item,
            )

        if content:
            if content.lstrip().startswith("{"):
                try:
                    return validate_plan(content, self.registry)
                except ValueError:
                    pass
            return AgentPlan(intent="chat", reply=content)

        return None

    def plan(
        self,
        user_message: str,
        recent_history: list[dict[str, str]],
        memories_text: str,
        active_app: str = "",
    ) -> AgentPlan:
        native_plan = self._plan_native(
            user_message=user_message,
            recent_history=recent_history,
            memories_text=memories_text,
            active_app=active_app,
        )
        if native_plan is not None:
            return native_plan

        messages = self.build_messages(user_message, recent_history, memories_text, active_app=active_app)
        raw = self.llm.complete(
            messages=messages,
            max_tokens=240,
            temperature=0.1,
            json_mode=True,
        )
        try:
            return validate_plan(raw, self.registry)
        except ValueError as first_error:
            repair_messages = messages + [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": (
                        f"Invalid JSON plan ({first_error}). "
                        "Return ONLY valid JSON matching the schema and allowed tools."
                    ),
                },
            ]
            repaired_raw = self.llm.complete(
                messages=repair_messages,
                max_tokens=240,
                temperature=0.0,
                json_mode=True,
            )
            return validate_plan(repaired_raw, self.registry)
