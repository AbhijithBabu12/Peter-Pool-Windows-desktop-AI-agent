from __future__ import annotations

from datetime import datetime
from typing import Protocol

from backend.agent.validator import AgentPlan, validate_plan
from backend.tools import applications
from backend.tools.registry import ToolRegistry


class PlannerModel(Protocol):
    def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 240,
        temperature: float = 0.1,
        json_mode: bool = False,
    ) -> str: ...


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
- For opening folders (e.g. "videos", "downloads", "desktop") use open_folder(folder=...). For playing local movies/videos from disk/folders, use play_local_media(query=..., folder=...), NOT play_youtube.
- For checking incoming WhatsApp or Gmail alerts use list_alerts/check_alerts_now; to mute or prioritize senders/keywords use add_alert_rule.
- Never attach transient "memory" like last_action during execute_task.
- "save_memory": save preference/project/fact in "memory" + short "reply".
- "chat": reply directly in "reply" when no tool fits. Use clean plain text (never Markdown **, __, or backticks).
- "clarify": ask for missing info in "reply".

Schema: {{"intent":"chat|execute_task|save_memory|clarify","reply":"","actions":[{{"tool":"","arguments":{{}}}}],"memory":{{"category":"fact","key":"","value":""}}}}

Tools:
{tools}

Context & Memories:
{memories}"""


class AgentPlanner:
    """Translates natural language into a validated AgentPlan using the configured tier."""

    def __init__(self, llm: PlannerModel, registry: ToolRegistry) -> None:
        self.llm = llm
        self.registry = registry

    def build_messages(
        self,
        user_message: str,
        recent_history: list[dict[str, str]],
        memories_text: str,
        active_app: str = "",
    ) -> list[dict[str, str]]:
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        profiles = applications.list_chrome_profiles()
        profiles_text = (
            ", ".join(p["name"] or p["directory"] for p in profiles)
            if profiles
            else "none"
        )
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

    def plan(
        self,
        user_message: str,
        recent_history: list[dict[str, str]],
        memories_text: str,
        active_app: str = "",
    ) -> AgentPlan:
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
