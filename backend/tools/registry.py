from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, TYPE_CHECKING

from backend.alerts.hub import AlertHub
from backend.database.db import Database
from backend.tools import (
    applications,
    browser,
    desktop,
    files,
    keyboard,
    reminders,
    screen,
    spotify_actions,
    system,
    whatsapp_actions,
)

if TYPE_CHECKING:
    from backend.alerts.manager import AlertManager


def _parse_type_expr(type_expr: str) -> dict[str, Any]:
    expr = type_expr.strip()
    if "|" in expr and '"' in expr:
        enum_vals = re.findall(r'"([^"]+)"', expr)
        if enum_vals:
            return {"type": "string", "enum": enum_vals}
    low = expr.lower()
    if low == "int":
        return {"type": "integer"}
    if low == "bool":
        return {"type": "boolean"}
    if low == "float":
        return {"type": "number"}
    return {"type": "string"}


def _signature_to_parameters(sig: str) -> dict[str, Any]:
    """Convert compact ToolSpec.signature into an OpenAI-compatible JSON Schema object."""
    inner_match = re.search(r"\((.*)\)\s*$", sig)
    inner = inner_match.group(1).strip() if inner_match else ""
    properties: dict[str, Any] = {}
    required: list[str] = []
    if not inner:
        return {"type": "object", "properties": properties, "required": required}

    for raw_part in inner.split(","):
        part = raw_part.strip()
        if ":" not in part:
            continue
        raw_name, raw_type = part.split(":", 1)
        is_opt = raw_name.strip().endswith("?")
        name = raw_name.strip().rstrip("?").strip()
        if not name:
            continue
        properties[name] = _parse_type_expr(raw_type)
        if not is_opt:
            required.append(name)

    return {"type": "object", "properties": properties, "required": required}


def _whatsapp_delete_confirmation(args: dict[str, Any]) -> str:
    scope_label = "Delete for everyone" if args.get("for_everyone", True) else "Delete for me"
    msg_q = str(args.get("message_text") or "").strip()
    target_desc = f" matching '{msg_q}'" if msg_q else ""
    return f"Confirm: run '{scope_label}' on your outgoing WhatsApp message{target_desc}? Reply 'yes' or 'confirm' to proceed."


@dataclass(frozen=True)
class ToolSpec:
    name: str
    signature: str
    description: str
    handler: Callable[..., dict[str, Any]]
    requires_confirmation: bool = False
    confirmation_prompt: Callable[[dict[str, Any]], str] | None = None


class ToolRegistry:
    """Explicit registry of validated desktop tools exposed to the agent."""

    def __init__(self, db: Database, alert_manager: AlertManager | None = None) -> None:
        self.db = db
        self.alert_manager = alert_manager
        self._fallback_hub: AlertHub | None = None
        self._tools: dict[str, ToolSpec] = {
            "get_current_time": ToolSpec(
                name="get_current_time",
                signature="get_current_time()",
                description="Get current local date and time.",
                handler=system.get_current_time,
            ),
            "get_system_info": ToolSpec(
                name="get_system_info",
                signature="get_system_info()",
                description="Get RAM, disk, and battery status.",
                handler=system.get_system_info,
            ),
            "open_application": ToolSpec(
                name="open_application",
                signature="open_application(application: str, profile?: str)",
                description="Launch any allowed or Start Menu app (notepad, chrome, brave, edge, spotify, whatsapp, etc.). Optional Chrome profile name.",
                handler=applications.open_application,
            ),
            "open_chrome_profile": ToolSpec(
                name="open_chrome_profile",
                signature="open_chrome_profile(profile: str, url?: str)",
                description="Open a specific Google Chrome profile by name (e.g. Mclovin, Person 1, Work).",
                handler=applications.open_chrome_profile,
            ),
            "close_application": ToolSpec(
                name="close_application",
                signature="close_application(application: str)",
                description="Close a running desktop app.",
                handler=applications.close_application,
            ),
            "list_known_apps": ToolSpec(
                name="list_known_apps",
                signature="list_known_apps()",
                description="List available built-in and Start Menu apps.",
                handler=applications.list_known_apps,
            ),
            "open_url": ToolSpec(
                name="open_url",
                signature='open_url(url: str, profile?: str, browser?: "brave"|"chrome"|"edge")',
                description="Open an http/https URL in the browser (optionally targeting Brave, Edge, or a Chrome profile).",
                handler=browser.open_url,
            ),
            "web_search": ToolSpec(
                name="web_search",
                signature='web_search(query: str, engine?: "google"|"youtube"|"github"|"bing", browser?: "brave"|"chrome"|"edge")',
                description="Search Google, YouTube, or GitHub.",
                handler=browser.web_search,
            ),
            "play_youtube": ToolSpec(
                name="play_youtube",
                signature='play_youtube(query: str, browser?: "brave"|"chrome"|"edge")',
                description="Find and auto-play a video on YouTube.",
                handler=browser.play_youtube,
            ),
            "media_control": ToolSpec(
                name="media_control",
                signature='media_control(action: "play_pause"|"next"|"previous"|"volume_up"|"volume_down"|"mute", steps?: int, target_app?: str)',
                description="Control system audio volume or media playback.",
                handler=desktop.media_control,
            ),
            "play_spotify": ToolSpec(
                name="play_spotify",
                signature="play_spotify(query?: str)",
                description="Play/pause Spotify or search a song/artist in Spotify Desktop.",
                handler=spotify_actions.play_spotify,
            ),
            "send_whatsapp_message": ToolSpec(
                name="send_whatsapp_message",
                signature="send_whatsapp_message(contact: str, message: str, send?: bool)",
                description="Find a contact in WhatsApp Desktop and send or draft a message.",
                handler=whatsapp_actions.send_whatsapp_message,
            ),
            "select_whatsapp_message": ToolSpec(
                name="select_whatsapp_message",
                signature="select_whatsapp_message(message_text?: str, contact?: str)",
                description="Select a message bubble in WhatsApp Desktop (active chat or named contact).",
                handler=lambda message_text="", contact="": whatsapp_actions.select_whatsapp_message(
                    message_text=message_text, contact=contact
                ),
            ),
            "delete_whatsapp_message": ToolSpec(
                name="delete_whatsapp_message",
                signature="delete_whatsapp_message(message_text?: str, contact?: str, for_everyone?: bool, confirmed?: bool)",
                description="Delete an outgoing sent message in WhatsApp Desktop (requires confirmed=True).",
                handler=lambda message_text="", contact="", for_everyone=True, confirmed=False: whatsapp_actions.delete_whatsapp_message(
                    message_text=message_text,
                    contact=contact,
                    for_everyone=for_everyone,
                    confirmed=confirmed,
                ),
                requires_confirmation=True,
                confirmation_prompt=_whatsapp_delete_confirmation,
            ),
            "switch_window": ToolSpec(
                name="switch_window",
                signature="switch_window(title: str)",
                description="Focus an open window by title.",
                handler=desktop.switch_window,
            ),
            "take_screenshot": ToolSpec(
                name="take_screenshot",
                signature="take_screenshot(filename?: str)",
                description="Save a screen capture PNG to workspace/screenshots.",
                handler=desktop.take_screenshot,
            ),
            "read_screen": ToolSpec(
                name="read_screen",
                signature="read_screen(question?: str, window_title?: str)",
                description="Read and understand what is visible on screen using Windows UI Automation + Gemini Vision.",
                handler=screen.read_screen,
            ),
            "click_screen_element": ToolSpec(
                name="click_screen_element",
                signature="click_screen_element(label: str, window_title?: str)",
                description="Find a visible button/tab/control by label on screen and click it.",
                handler=screen.click_screen_element,
            ),
            "get_clipboard": ToolSpec(
                name="get_clipboard",
                signature="get_clipboard()",
                description="Read current clipboard text.",
                handler=desktop.get_clipboard,
            ),
            "set_clipboard": ToolSpec(
                name="set_clipboard",
                signature="set_clipboard(text: str)",
                description="Copy text to the Windows clipboard.",
                handler=desktop.set_clipboard,
            ),
            "type_text": ToolSpec(
                name="type_text",
                signature="type_text(text: str, target_window?: str, new_tab?: bool)",
                description="Type text into the active or named window.",
                handler=keyboard.type_text,
            ),
            "press_hotkey": ToolSpec(
                name="press_hotkey",
                signature='press_hotkey(hotkey: "ctrl+s"|"ctrl+a"|"ctrl+c"|"ctrl+v"|"ctrl+z"|"ctrl+n"|"ctrl+f"|"ctrl+l"|"enter"|"tab"|"esc", target_window?: str)',
                description="Press an allowlisted editing shortcut.",
                handler=keyboard.press_hotkey,
            ),
            "create_folder": ToolSpec(
                name="create_folder",
                signature="create_folder(path: str, location?: str)",
                description="Create a folder in the specified File Explorer location (e.g. Desktop, Downloads, Documents, or explicit path).",
                handler=files.create_folder,
            ),
            "open_folder": ToolSpec(
                name="open_folder",
                signature="open_folder(folder: str)",
                description="Open a user folder (videos, downloads, documents, desktop, music, screenshots, workspace, or subfolder) in File Explorer.",
                handler=lambda folder: files.open_folder(folder=folder),
            ),
            "play_local_media": ToolSpec(
                name="play_local_media",
                signature="play_local_media(query?: str, folder?: str)",
                description="Find and play a local movie, video, or audio file from Videos, Downloads, Music, or workspace in VLC/default player.",
                handler=lambda query="", folder="": files.play_local_media(query=query, folder=folder),
            ),
            "create_file": ToolSpec(
                name="create_file",
                signature="create_file(path: str, content?: str, location?: str)",
                description="Create/overwrite a file in the specified File Explorer location (Desktop, Downloads, Documents, or explicit path).",
                handler=files.create_file,
            ),
            "write_file": ToolSpec(
                name="write_file",
                signature="write_file(path: str, content: str, append?: bool)",
                description="Write or append text to a file in allowed workspace.",
                handler=files.write_file,
            ),
            "read_file": ToolSpec(
                name="read_file",
                signature="read_file(path: str)",
                description="Read a file inside allowed workspace.",
                handler=files.read_file,
            ),
            "list_files": ToolSpec(
                name="list_files",
                signature="list_files(path?: str)",
                description="List files in an allowed workspace folder.",
                handler=files.list_files,
            ),
            "search_files": ToolSpec(
                name="search_files",
                signature="search_files(query: str, path?: str)",
                description="Find matching files or project folders, newest first.",
                handler=files.search_files,
            ),
            "create_reminder": ToolSpec(
                name="create_reminder",
                signature="create_reminder(title: str, remind_at: str)",
                description="Save a reminder (ISO, '7 PM', 'tomorrow 9 AM', or 'in 10 minutes').",
                handler=lambda title, remind_at: reminders.create_reminder(self.db, title, remind_at),
            ),
            "list_reminders": ToolSpec(
                name="list_reminders",
                signature="list_reminders(status?: str)",
                description="List saved reminders.",
                handler=lambda status=None: reminders.list_reminders(self.db, status=status),
            ),
            "cancel_reminder": ToolSpec(
                name="cancel_reminder",
                signature="cancel_reminder(reminder_id: int)",
                description="Cancel a pending reminder by ID.",
                handler=lambda reminder_id: reminders.cancel_reminder(self.db, int(reminder_id)),
            ),
            "list_alerts": ToolSpec(
                name="list_alerts",
                signature="list_alerts(source?: str, status?: str)",
                description="List incoming WhatsApp or Gmail alerts (source: all|whatsapp|gmail, status: unread|read|all).",
                handler=self._tool_list_alerts,
            ),
            "check_alerts_now": ToolSpec(
                name="check_alerts_now",
                signature="check_alerts_now(source?: str)",
                description="Poll WhatsApp & Gmail watchers right now for new alerts.",
                handler=self._tool_check_alerts_now,
            ),
            "add_alert_rule": ToolSpec(
                name="add_alert_rule",
                signature="add_alert_rule(source: str, rule_type: str, pattern: str)",
                description="Add VIP, mute, or keyword filter rule for alerts (source: all|whatsapp|gmail, rule_type: vip|mute|keyword).",
                handler=self._tool_add_alert_rule,
            ),
            "mark_alerts_read": ToolSpec(
                name="mark_alerts_read",
                signature="mark_alerts_read(source?: str)",
                description="Mark unread WhatsApp or Gmail alerts as read.",
                handler=self._tool_mark_alerts_read,
            ),
        }

    def _hub(self) -> AlertHub:
        if self.alert_manager is not None:
            return self.alert_manager.hub
        if self._fallback_hub is None:
            self._fallback_hub = AlertHub(self.db)
        return self._fallback_hub

    def _tool_list_alerts(self, source: str | None = None, status: str | None = "unread") -> dict[str, Any]:
        hub = self._hub()
        items = hub.list_alerts(source=source, status=status, limit=12)
        return {
            "source": source or "all",
            "status": status or "all",
            "unread_count": hub.unread_count(),
            "alerts": items,
        }

    def _tool_check_alerts_now(self, source: str | None = None) -> dict[str, Any]:
        if self.alert_manager is not None:
            new_items = self.alert_manager.check_once(force=True)
        else:
            new_items = []
        hub = self._hub()
        unread = hub.list_alerts(source=source, status="unread", limit=10)
        return {
            "new_count": len(new_items),
            "new_alerts": new_items,
            "unread_count": hub.unread_count(),
            "alerts": unread,
        }

    def _tool_add_alert_rule(self, source: str, rule_type: str, pattern: str) -> dict[str, Any]:
        rule = self._hub().add_rule(source=source, rule_type=rule_type, pattern=pattern)
        return {"rule": rule}

    def _tool_mark_alerts_read(self, source: str | None = None) -> dict[str, Any]:
        updated = self._hub().mark_all_read(source=source)
        return {"marked_read": updated, "source": source or "all"}

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def list_names(self) -> list[str]:
        return list(self._tools.keys())

    def requires_confirmation_for(self, name: str) -> bool:
        spec = self._tools.get(name)
        return bool(spec and spec.requires_confirmation)

    def confirmation_prompt_for(self, name: str, arguments: dict[str, Any]) -> str:
        spec = self._tools.get(name)
        if spec and spec.confirmation_prompt is not None:
            return spec.confirmation_prompt(arguments)
        return f"Confirm running '{name}'? Reply 'yes' or 'confirm' to proceed."

    def format_for_prompt(self) -> str:
        """Ultra-compact tool menu to minimize prompt-eval latency on Qwen 1.5B."""
        return "\n".join(
            f"- {spec.signature}"
            for spec in self._tools.values()
        )

    def to_openai_tools(self, include_memory_tool: bool = True) -> list[dict[str, Any]]:
        """Build OpenAI/Groq/Gemini-compatible function-calling schemas for all registered tools."""
        schemas: list[dict[str, Any]] = [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": _signature_to_parameters(spec.signature),
                },
            }
            for spec in self._tools.values()
        ]
        if include_memory_tool:
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": "save_memory",
                        "description": "Save a durable user preference, project detail, or personal fact for future sessions.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "category": {"type": "string", "enum": ["preference", "project", "fact"]},
                                "key": {"type": "string"},
                                "value": {"type": "string"},
                            },
                            "required": ["category", "key", "value"],
                        },
                    },
                }
            )
        return schemas

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        spec = self._tools.get(name)
        if spec is None:
            raise ValueError(f"Unknown tool: '{name}'")
        return spec.handler(**arguments)
