from __future__ import annotations

import json
import re
from typing import Any, Iterator

from backend.agent.executor import StepResult, ToolExecutor
from backend.agent.fast_paths import is_pure_chat_query, try_fast_plan
from backend.agent.multi_agent import MemoryExtractor, ResearcherAgent, WriterAgent
from backend.agent.planner import AgentPlanner
from backend.agent.reply_formatter import format_step_reply
from backend.agent.validator import ActionCall, AgentPlan
from backend.config import get_settings
from backend.llm.mobile_llm_client import MobileLLM
from backend.llm.model_router import ModelRouter
from backend.memory.conversation import ConversationManager
from backend.memory.long_term import LongTermMemory
from backend.memory.task_memory import TaskMemory
from backend.tools import files
from backend.tools.registry import ToolRegistry
from backend.tools.screen import _sanitize_plain_text

_is_pure_chat_query = is_pure_chat_query
_format_step_reply = format_step_reply


class _SmartPlannerAdapter:
    """Routes planner completions through ModelRouter's 'smart' tier (falls back to Note 9)."""

    def __init__(self, router: ModelRouter) -> None:
        self.router = router
        self.last_model_used: str = ""

    def supports_native_tools(self) -> bool:
        return self.router.smart_enabled

    def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int = 420,
        temperature: float = 0.1,
    ) -> dict[str, Any] | None:
        res = self.router.complete_with_tools(
            tier="smart",
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        if res is not None and res.get("model_used"):
            self.last_model_used = str(res["model_used"])
        return res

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
        self._pending_creations: dict[int, dict[str, Any]] = {}

    def _try_fast_plan(
        self,
        user_message: str,
        active_app: str = "",
        last_yt_query: str = "",
        active_folder: str = "",
    ) -> AgentPlan | None:
        return try_fast_plan(
            user_message,
            active_app=active_app,
            last_yt_query=last_yt_query,
            active_folder=active_folder,
        )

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

    def _enrich_actions(
        self,
        actions: list[ActionCall],
        user_message: str,
        conv_id: int,
        context_text: str,
    ) -> Iterator[tuple[dict[str, Any] | None, list[ActionCall]]]:
        """Apply session defaults (browser/profile/screen window) and run WriterAgent when needed."""
        active_chrome_prof = self._active_chrome_profiles.get(conv_id, "")
        active_browser = self._active_browsers.get(conv_id, "")
        enriched: list[ActionCall] = []

        for action in actions:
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
                yield {"type": "stage", "agent": "writer", "message": f"Composing content for {act_to_run.tool}..."}, []
                enriched.append(self.writer.compose_for_action(user_message, act_to_run, context_text))
            else:
                enriched.append(act_to_run)

        yield None, enriched

    def _update_session_context(self, conv_id: int, steps: list[StepResult], current_active_app: str) -> str:
        """Persist active app, browser, profile, folder, screen window, and YouTube query state."""
        new_active_app = self._infer_active_app(steps)
        if new_active_app:
            self.conversations.set_active_app(conv_id, new_active_app)
            current_active_app = new_active_app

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

        return current_active_app

    def _gate_confirmation(self, conv_id: int, plan: AgentPlan) -> AgentPlan:
        """Intercept registry tools marked requires_confirmation=True until user confirms."""
        for act in plan.actions:
            if self.registry.requires_confirmation_for(act.tool) and not act.arguments.get("confirmed"):
                confirmed_args = dict(act.arguments)
                confirmed_args["confirmed"] = True
                self._pending_confirmations[conv_id] = ActionCall(
                    tool=act.tool,
                    arguments=confirmed_args,
                )
                return AgentPlan(
                    intent="clarify",
                    reply=self.registry.confirmation_prompt_for(act.tool, confirmed_args),
                )
        return plan

    @staticmethod
    def _has_explicit_creation_location(user_message: str, path: str, location: str) -> bool:
        if location.strip():
            return True
        if re.search(r"[/\\:]", path):
            return True
        if re.search(r"(?:[a-zA-Z]:[/\\]|[/\\])", user_message):
            return True
        low = user_message.lower()
        return bool(
            re.search(
                r"\b(?:in|on|at|inside|under|into)\s+(?:the\s+|my\s+)?(?:desktop|downloads?|documents?|docs|videos?|pictures?|photos?|music|screenshots?|peter\s+pool\s+screenshots|workspace|onedrive|home|folder|directory|here)\b",
                low,
            )
        )

    def _gate_creation_location(
        self,
        conv_id: int,
        plan: AgentPlan,
        user_message: str,
        findings_count: int = 0,
    ) -> AgentPlan:
        """Ask where in File Explorer to create files/folders when no destination was provided."""
        if plan.intent != "execute_task" or not plan.actions:
            return plan
        low_msg = user_message.lower()
        create_acts = [a for a in plan.actions if a.tool in ("create_folder", "create_file")]
        if not create_acts:
            return plan

        missing_targets: list[str] = []
        for act in create_acts:
            raw_path = str(act.arguments.get("path") or "").strip()
            raw_loc = str(act.arguments.get("location") or "").strip()
            if self._has_explicit_creation_location(user_message, raw_path, raw_loc):
                continue
            # Allow workspace summary writes when Researcher matched workspace files and user didn't ask to create a file/folder
            if (
                act.tool == "create_file"
                and findings_count > 0
                and not re.search(r"\b(?:create|make|new)\b", low_msg)
            ):
                continue
            kind = "folder" if act.tool == "create_folder" else "file"
            missing_targets.append(f"{kind} '{raw_path}'" if raw_path else kind)

        if not missing_targets:
            return plan

        self._pending_creations[conv_id] = {
            "actions": list(plan.actions),
            "original_message": user_message,
        }
        what = " and ".join(missing_targets[:2])
        return AgentPlan(
            intent="clarify",
            reply=(
                f"Where in File Explorer should I create {what}? "
                "(For example: Desktop, Downloads, Documents, Videos, Pictures, or a full folder path)"
            ),
            actions=[],
        )

    @staticmethod
    def _parse_location_reply(reply_text: str) -> str | None:
        cleaned = reply_text.strip().rstrip(".!?").strip()
        if not cleaned or len(cleaned) > 160:
            return None
        cleaned = re.sub(
            r"^(?:create\s+(?:it\s+)?|put\s+(?:it\s+)?|save\s+(?:it\s+)?)?(?:in|on|at|inside|under|into)\s+",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip()
        cleaned = re.sub(r"^(?:the|my)\s+", "", cleaned, flags=re.IGNORECASE).strip()
        if not cleaned:
            return None
        low = cleaned.lower()
        if low.startswith(("open ", "play ", "what ", "who ", "how ", "check ", "list ", "show ", "remind ", "remember ", "send ", "message ", "delete ")):
            return None
        try:
            files.resolve_creatable_dir(cleaned)
            return cleaned
        except PermissionError:
            return cleaned
        except Exception:
            return None

    def _stream_chat_reply(
        self,
        user_message: str,
        conv_id: int,
        recent_history: list[dict[str, str]],
        active_app: str,
    ) -> Iterator[dict[str, Any]]:
        """Stream conversational/capability replies directly with Markdown stripping."""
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
        model_used = "local · fast-path"
        raw_chunks: list[str] = []
        tail_hold = ""
        reply_budget = 1800 if (len(user_message) > 300 or "\n" in user_message) else 750
        for delta, used_label in self.router.stream_with_meta(
            tier="smart",
            messages=chat_messages,
            max_tokens=reply_budget,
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

    def analyze_uploaded_file(
        self,
        filename: str,
        file_text: str,
        prompt: str = "",
        conversation_id: int | None = None,
    ) -> dict[str, Any]:
        """Answer/explain/summarize an uploaded code or document file cleanly in session memory."""
        settings = get_settings()
        clean_prompt = prompt.strip() or "Explain and summarize this file clearly."
        conv_id = self.conversations.ensure_conversation(
            conversation_id=conversation_id,
            title_hint=f"File: {filename} - {clean_prompt}",
        )
        recent_history = self.conversations.get_recent_messages(
            conv_id,
            limit=settings.history_window,
        )
        # Keep stored user turn compact so follow-ups don't overflow small context windows
        stored_snippet = file_text if len(file_text) <= 2400 else f"{file_text[:2400]}\n...[truncated in history]"
        self.conversations.add_message(
            conv_id,
            "user",
            f"[File: {filename}] {clean_prompt}\n\n{stored_snippet}",
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "You are Peter Pool, a helpful desktop AI assistant analyzing an uploaded file. "
                    "Output clean plain text ONLY — NEVER use Markdown formatting like **, *, #, or backticks; "
                    "use simple '-' bullets or clear plain line indentation for code references."
                ),
            },
            *recent_history,
            {
                "role": "user",
                "content": f"Uploaded file: {filename}\nTask: {clean_prompt}\n\n--- FILE CONTENT ---\n{file_text}",
            },
        ]
        raw, used_label = self.router.complete_with_meta(
            tier="smart",
            messages=messages,
            max_tokens=2000,
            temperature=0.2,
        )
        clean_reply = _sanitize_plain_text(raw) or "Done."
        self.conversations.add_message(conv_id, "assistant", clean_reply)
        return {
            "conversation_id": conv_id,
            "intent": "file",
            "model_used": used_label,
            "reply": clean_reply,
        }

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
        pending_creation = self._pending_creations.get(conv_id)
        fast_plan: AgentPlan | None = None
        context_text = "None."
        findings_count = 0
        plan_user_message = user_message
        model_used = "local · fast-path"
        resolved_pending_creation = False

        if pending_action is not None:
            if lower_msg in ("yes", "yes please", "confirm", "yes delete", "delete it", "ok", "okay", "do it", "proceed"):
                self._pending_confirmations.pop(conv_id, None)
                plan = AgentPlan(intent="execute_task", actions=[pending_action])
                yield {"type": "stage", "agent": "triage", "message": "Confirmed pending action."}
            elif lower_msg in ("no", "cancel", "stop", "nevermind", "nope", "dont", "don't"):
                self._pending_confirmations.pop(conv_id, None)
                plan = AgentPlan(intent="chat", reply=f"Cancelled pending action ({pending_action.tool}).")
            else:
                self._pending_confirmations.pop(conv_id, None)
                pending_action = None

        if pending_action is None and pending_creation is not None:
            if lower_msg in ("no", "cancel", "stop", "nevermind", "nope", "dont", "don't"):
                self._pending_creations.pop(conv_id, None)
                plan = AgentPlan(intent="chat", reply="Cancelled creating the file or folder.")
                resolved_pending_creation = True
            else:
                loc_choice = self._parse_location_reply(user_message)
                self._pending_creations.pop(conv_id, None)
                if loc_choice is not None:
                    updated_actions: list[ActionCall] = []
                    for act in pending_creation["actions"]:
                        if act.tool in ("create_folder", "create_file") and not str(act.arguments.get("location") or "").strip():
                            new_args = dict(act.arguments)
                            new_args["location"] = loc_choice
                            updated_actions.append(ActionCall(tool=act.tool, arguments=new_args))
                        else:
                            updated_actions.append(act)
                    plan = AgentPlan(intent="execute_task", actions=updated_actions)
                    plan_user_message = str(pending_creation.get("original_message") or user_message)
                    resolved_pending_creation = True
                    yield {"type": "stage", "agent": "triage", "message": f"Creating in {loc_choice}..."}

        if pending_action is None and not resolved_pending_creation:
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
                yield from self._stream_chat_reply(user_message, conv_id, recent_history, active_app)
                return
            else:
                yield {"type": "stage", "agent": "researcher", "message": "Searching memories & workspace files..."}
                findings = self.researcher.gather(user_message)
                findings_count = len(findings.get("files", []))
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

        plan = self._gate_confirmation(conv_id, plan)
        if not resolved_pending_creation:
            plan = self._gate_creation_location(conv_id, plan, user_message, findings_count=findings_count)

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

        all_steps: list[StepResult] = []
        final_actions: list[ActionCall] = []
        task_id: int | None = None
        all_ok = True
        reply = ""

        # Execute up to 3 Observe -> Act rounds when planner sets followup=True
        for round_idx in range(3):
            if not plan.actions:
                break

            enriched_actions: list[ActionCall] = []
            for ev, built in self._enrich_actions(plan.actions, plan_user_message, conv_id, context_text):
                if ev is not None:
                    yield ev
                else:
                    enriched_actions = built

            if task_id is None:
                task_id = self.task_memory.create_task(conv_id, user_message)
            yield {"type": "stage", "agent": "executor", "message": f"Executing {len(enriched_actions)} tool(s)..."}
            round_steps = self.executor.execute_actions(
                actions=enriched_actions,
                task_id=task_id,
                conversation_id=conv_id,
            )
            for s in round_steps:
                yield {"type": "step", "step": s.to_dict()}

            all_steps.extend(round_steps)
            final_actions.extend(enriched_actions)
            active_app = self._update_session_context(conv_id, round_steps, active_app)
            all_ok = all(s.status == "success" for s in all_steps)

            if not plan.followup or not all(s.status == "success" for s in round_steps) or round_idx == 2:
                break

            obs_lines = [
                f"{s.tool}: {json.dumps(s.output, ensure_ascii=False)[:600]}"
                for s in round_steps
            ]
            yield {"type": "stage", "agent": "planner", "message": "Analyzing observation for next step..."}
            next_plan = self.planner.plan(
                user_message=f"{user_message}\n\n[Observed tool results]\n" + "\n".join(obs_lines),
                recent_history=recent_history,
                memories_text=context_text,
                active_app=active_app,
            )
            next_plan = self._gate_confirmation(conv_id, next_plan)
            if next_plan.actions:
                plan = next_plan
            else:
                if next_plan.reply.strip():
                    reply = _sanitize_plain_text(next_plan.reply.strip())
                break

        if task_id is not None:
            if not reply:
                reply = format_step_reply(all_steps)
            self.task_memory.finish_task(
                task_id=task_id,
                status="completed" if all_ok else "failed",
                result_summary=reply,
            )
        else:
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

        if fast_plan is None and saved_memory is None and all_ok and not final_actions:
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
                "steps": [s.to_dict() for s in all_steps],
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
