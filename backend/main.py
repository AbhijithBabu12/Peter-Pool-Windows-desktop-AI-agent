from __future__ import annotations

from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
from typing import Literal

# Allow running `uvicorn main:app` from inside `backend/` as well as project root.
_ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import APIError
from pydantic import BaseModel, Field

from backend.agent.controller import AgentController
from backend.alerts.hub import AlertHub
from backend.alerts.manager import AlertManager
from backend.config import Settings, get_settings
from backend.database.db import Database
from backend.llm.mobile_llm_client import MobileLLM
from backend.llm.model_router import ModelRouter
from backend.memory.conversation import ConversationManager
from backend.memory.long_term import LongTermMemory
from backend.memory.task_memory import TaskMemory
from backend.scheduler import ReminderScheduler
from backend.tools import reminders as reminder_tools
from backend.tools.registry import ToolRegistry
from backend.voice import VoiceTranscriber


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    max_tokens: int = Field(default=300, ge=1, le=2048)
    temperature: float = Field(default=0.7, ge=0, le=2)


class AgentRunRequest(BaseModel):
    message: str = Field(min_length=1, max_length=100_000)
    conversation_id: int | None = None


class MemoryCreateRequest(BaseModel):
    category: str = Field(default="fact", min_length=1, max_length=40)
    key: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=500)


class ReminderCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    remind_at: str = Field(min_length=1, max_length=64)


class LlmConfigRequest(BaseModel):
    url: str | None = Field(default=None, min_length=4, max_length=200)
    provider: str | None = Field(default=None, max_length=40)
    smart_url: str | None = Field(default=None, max_length=250)
    smart_model: str | None = Field(default=None, max_length=120)
    smart_api_key: str | None = Field(default=None, max_length=250)


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: str | None = Field(default=None, max_length=80)


class AlertRuleCreateRequest(BaseModel):
    source: str = Field(default="all", min_length=1, max_length=40)
    rule_type: Literal["vip", "mute", "keyword"]
    pattern: str = Field(min_length=1, max_length=120)


class AlertWatcherConfigRequest(BaseModel):
    whatsapp_enabled: bool | None = None
    gmail_enabled: bool | None = None
    gmail_primary_only: bool | None = None
    win_toast_enabled: bool | None = None
    gmail_email: str | None = Field(default=None, max_length=160)
    gmail_app_password: str | None = Field(default=None, max_length=160)


class AlertTestRequest(BaseModel):
    source: Literal["whatsapp", "gmail"] = "whatsapp"
    sender: str = Field(default="WhatsApp Test", min_length=1, max_length=120)
    title: str = Field(default="Hey, checking Peter Pool alerts!", min_length=1, max_length=200)
    body: str = Field(default="", max_length=300)


def create_app(
    settings: Settings | None = None,
    llm_client: MobileLLM | None = None,
    enable_scheduler: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    db = Database(cfg.resolved_db_path())
    llm = llm_client or MobileLLM(
        base_url=cfg.mobile_llm_url,
        model=cfg.mobile_llm_model,
        timeout=cfg.mobile_llm_timeout,
    )
    router = ModelRouter(
        local_llm=llm,
        smart_url=cfg.smart_llm_url,
        smart_model=cfg.smart_llm_model,
        smart_api_key=cfg.smart_llm_api_key,
    )
    conversations = ConversationManager(db)
    long_term_memory = LongTermMemory(db)
    task_memory = TaskMemory(db)
    alert_hub = AlertHub(db=db, settings=cfg)
    alert_manager = AlertManager(hub=alert_hub)
    registry = ToolRegistry(db, alert_manager=alert_manager)
    controller = AgentController(
        llm=llm,
        conversations=conversations,
        long_term_memory=long_term_memory,
        task_memory=task_memory,
        registry=registry,
        router=router,
    )
    scheduler = ReminderScheduler(db=db)
    transcriber = VoiceTranscriber(
        groq_model=cfg.stt_model,
        allow_gemini_audio=cfg.gemini_audio_fallback,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            from backend.tools.files import get_screenshots_dir

            get_screenshots_dir()
        except Exception:
            pass
        if enable_scheduler:
            scheduler.start()
            alert_manager.start()
            transcriber.prewarm_async()
        try:
            yield
        finally:
            if enable_scheduler:
                alert_manager.stop()
                scheduler.stop()

    app = FastAPI(
        title="Phone-Powered Desktop Agent API",
        version="0.3.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.db = db
    app.state.llm = llm
    app.state.router = router
    app.state.controller = controller
    app.state.scheduler = scheduler
    app.state.alert_hub = alert_hub
    app.state.alert_manager = alert_manager
    app.state.transcriber = transcriber

    @app.get("/health")
    def health():
        st = router.status()
        return {
            "status": "paused" if scheduler.paused else "running",
            "paused": scheduler.paused,
            "model": llm.model,
            "llm_url": llm.base_url,
            "backend": "Samsung Galaxy Note 9",
            "db_path": str(db.db_path),
            "scheduler_enabled": enable_scheduler,
            "model_mode": st["mode"],
            "active_provider": st["provider"],
            "smart_model": st["smart_model"],
        }

    @app.post("/agent/pause")
    def pause_agent():
        scheduler.paused = True
        alert_manager.paused = True
        return {"paused": True}

    @app.post("/agent/resume")
    def resume_agent():
        scheduler.paused = False
        alert_manager.paused = False
        return {"paused": False}

    @app.get("/health/llm")
    def health_llm():
        return llm.check_health()

    @app.get("/config/models")
    def get_model_config():
        return router.status()

    @app.get("/config/models/available")
    def get_available_models():
        return router.list_available_models()

    @app.post("/config/llm")
    def update_llm_url(request: LlmConfigRequest):
        try:
            if request.url:
                llm.set_base_url(request.url)
            if (
                request.provider is not None
                or request.smart_url is not None
                or request.smart_model is not None
            ):
                router.configure_smart(
                    url=request.smart_url or "",
                    model=request.smart_model or "",
                    api_key=request.smart_api_key or "",
                    provider=request.provider or "",
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "llm_url": llm.base_url,
            "models": router.status(),
            "health": llm.check_health(),
        }

    @app.post("/voice/transcribe")
    async def voice_transcribe(
        audio: UploadFile = File(...),
        fast: bool = Query(default=False),
    ):
        wav_bytes = await audio.read()
        try:
            text = (
                transcriber.transcribe_wav_bytes(wav_bytes, fast=True)
                if fast
                else transcriber.transcribe_wav_bytes(wav_bytes)
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Voice transcription error: {exc}") from exc
        return {"text": text}

    @app.get("/voice/voices")
    def list_voice_presets():
        from backend.tts import DEFAULT_EDGE_VOICE, VOICE_PRESETS

        return {
            "voices": VOICE_PRESETS,
            "default_voice": getattr(settings, "tts_voice", "") or DEFAULT_EDGE_VOICE,
        }

    @app.post("/voice/speak")
    def voice_speak(request: SpeakRequest):
        from backend.tts import DEFAULT_EDGE_VOICE, clean_text_for_speech, synthesize_edge_mp3

        cleaned = clean_text_for_speech(request.text)
        if not cleaned:
            raise HTTPException(status_code=422, detail="No speakable text provided.")
        voice = (request.voice or getattr(settings, "tts_voice", "") or DEFAULT_EDGE_VOICE).strip()
        try:
            mp3_bytes = synthesize_edge_mp3(cleaned, voice=voice)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Neural TTS synthesis failed: {exc}") from exc
        if not mp3_bytes:
            raise HTTPException(status_code=502, detail="Neural TTS produced empty audio.")
        return Response(content=mp3_bytes, media_type="audio/mpeg")

    @app.post("/vision/analyze")
    async def vision_analyze(
        image: UploadFile = File(...),
        prompt: str = Form(default=""),
        mode: str = Form(default="auto"),
        conversation_id: int | None = Form(default=None),
    ):
        from backend.tools.screen import analyze_image_bytes

        raw = await image.read()
        fname = (image.filename or "image.png").strip() or "image.png"
        clean_prompt = prompt.strip()
        try:
            result = analyze_image_bytes(raw, prompt=clean_prompt, mode=mode)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Image OCR error: {exc}") from exc

        user_label = f"[Image: {fname}] {clean_prompt or 'Extract text (OCR) & summarize'}"
        conv_id = controller.conversations.ensure_conversation(
            conversation_id=conversation_id,
            title_hint=clean_prompt or f"OCR: {fname}",
        )
        controller.conversations.add_message(conv_id, "user", user_label)
        controller.conversations.add_message(conv_id, "assistant", result["reply"])
        return {
            "conversation_id": conv_id,
            "filename": fname,
            **result,
        }

    @app.post("/files/analyze")
    async def files_analyze(
        file: UploadFile = File(...),
        prompt: str = Form(default=""),
        conversation_id: int | None = Form(default=None),
    ):
        from backend.tools.files import IMAGE_FILE_EXTENSIONS, extract_uploaded_file_text
        from backend.tools.screen import analyze_image_bytes

        raw = await file.read()
        fname = (file.filename or "upload.txt").strip() or "upload.txt"
        clean_prompt = prompt.strip()
        ctype = (file.content_type or "").lower()
        if ctype.startswith("image/") or Path(fname).suffix.lower() in IMAGE_FILE_EXTENSIONS:
            try:
                result = analyze_image_bytes(raw, prompt=clean_prompt, mode="auto")
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            user_label = f"[Image: {fname}] {clean_prompt or 'Extract text (OCR) & summarize'}"
            conv_id = controller.conversations.ensure_conversation(
                conversation_id=conversation_id,
                title_hint=clean_prompt or f"OCR: {fname}",
            )
            controller.conversations.add_message(conv_id, "user", user_label)
            controller.conversations.add_message(conv_id, "assistant", result["reply"])
            return {
                "conversation_id": conv_id,
                "filename": fname,
                "size_bytes": len(raw),
                "truncated": False,
                **result,
            }

        try:
            extracted = extract_uploaded_file_text(fname, raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        try:
            res = controller.analyze_uploaded_file(
                filename=fname,
                file_text=extracted["text"],
                prompt=clean_prompt,
                conversation_id=conversation_id,
            )
        except APIError as exc:
            raise HTTPException(status_code=502, detail=f"LLM server error: {exc}") from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"File analysis error: {exc}") from exc

        return {
            "filename": fname,
            "size_bytes": extracted["size_bytes"],
            "truncated": extracted["truncated"],
            **res,
        }

    @app.post("/chat/stream")
    def chat_stream(request: ChatRequest):
        messages = [message.model_dump() for message in request.messages]
        try:
            token_stream = llm.stream(
                messages=messages,
                max_tokens=request.max_tokens,
                temperature=request.temperature,
            )
            return StreamingResponse(token_stream, media_type="text/plain")
        except APIError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Mobile LLM server error: {exc}",
            ) from exc

    @app.post("/agent/run")
    def agent_run(request: AgentRunRequest):
        try:
            return controller.run(
                user_message=request.message,
                conversation_id=request.conversation_id,
            )
        except APIError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Mobile LLM server error: {exc}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/agent/stream")
    def agent_stream(request: AgentRunRequest):
        def event_generator():
            try:
                for event in controller.run_stream(
                    user_message=request.message,
                    conversation_id=request.conversation_id,
                ):
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except APIError as exc:
                yield f"data: {json.dumps({'type': 'error', 'error': f'Mobile LLM server error: {exc}'})}\n\n"
            except Exception as exc:
                yield f"data: {json.dumps({'type': 'error', 'error': str(exc)})}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.get("/conversations")
    def list_conversations(limit: int = Query(default=30, ge=1, le=100)):
        return {"conversations": conversations.list_conversations(limit=limit)}

    @app.get("/conversations/{conversation_id}/messages")
    def get_conversation_messages(conversation_id: int):
        return {"messages": conversations.get_all_messages(conversation_id)}

    @app.get("/memories")
    def list_memories(category: str | None = None):
        return {"memories": long_term_memory.list_memories(category=category)}

    @app.post("/memories")
    def save_memory(request: MemoryCreateRequest):
        return {"memory": long_term_memory.save(request.category, request.key, request.value)}

    @app.delete("/memories/{memory_id}")
    def delete_memory(memory_id: int):
        deleted = long_term_memory.delete(memory_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Memory not found")
        return {"deleted": True, "id": memory_id}

    @app.get("/tasks")
    def list_tasks(limit: int = Query(default=30, ge=1, le=100)):
        return {"tasks": task_memory.list_tasks(limit=limit)}

    @app.get("/tasks/{task_id}/logs")
    def list_task_logs(task_id: int):
        return {"logs": task_memory.list_tool_logs(task_id=task_id)}

    @app.get("/reminders")
    def list_reminders(status: str | None = None):
        return reminder_tools.list_reminders(db, status=status)

    @app.get("/reminders/notifications")
    def list_reminder_notifications(since: int = Query(default=0, ge=0)):
        return scheduler.get_notifications(since_seq=since)

    @app.post("/reminders")
    def create_reminder(request: ReminderCreateRequest):
        try:
            return {"reminder": reminder_tools.create_reminder(db, request.title, request.remind_at)}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/reminders/{reminder_id}")
    def cancel_reminder(reminder_id: int):
        result = reminder_tools.cancel_reminder(db, reminder_id)
        if not result["cancelled"]:
            raise HTTPException(status_code=404, detail="Pending reminder not found")
        return result

    @app.get("/alerts")
    def list_alerts(
        source: str | None = None,
        status: str | None = "active",
        limit: int = Query(default=40, ge=1, le=100),
    ):
        return {
            "alerts": alert_hub.list_alerts(source=source, status=status, limit=limit),
            "unread_count": alert_hub.unread_count(),
        }

    @app.get("/alerts/notifications")
    def list_alert_notifications(since: int = Query(default=0, ge=0)):
        return alert_hub.get_notifications(since_seq=since)

    @app.post("/alerts/{alert_id}/read")
    def mark_alert_read(alert_id: int):
        if not alert_hub.set_status(alert_id, "read"):
            raise HTTPException(status_code=404, detail="Alert not found")
        return {"id": alert_id, "status": "read", "unread_count": alert_hub.unread_count()}

    @app.post("/alerts/{alert_id}/dismiss")
    def dismiss_alert(alert_id: int):
        if not alert_hub.set_status(alert_id, "dismissed"):
            raise HTTPException(status_code=404, detail="Alert not found")
        return {"id": alert_id, "status": "dismissed", "unread_count": alert_hub.unread_count()}

    @app.post("/alerts/read-all")
    def mark_all_alerts_read(source: str | None = None):
        updated = alert_hub.mark_all_read(source=source)
        return {"marked_read": updated, "unread_count": alert_hub.unread_count()}

    @app.get("/alerts/rules")
    def list_alert_rules(source: str | None = None):
        return {"rules": alert_hub.list_rules(source=source)}

    @app.post("/alerts/rules")
    def create_alert_rule(request: AlertRuleCreateRequest):
        try:
            return {"rule": alert_hub.add_rule(request.source, request.rule_type, request.pattern)}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/alerts/rules/{rule_id}")
    def delete_alert_rule(rule_id: int):
        if not alert_hub.delete_rule(rule_id):
            raise HTTPException(status_code=404, detail="Rule not found")
        return {"deleted": True, "id": rule_id}

    @app.get("/alerts/watchers")
    def get_alert_watchers():
        return alert_manager.watcher_status()

    @app.post("/alerts/watchers/config")
    def update_alert_watchers_config(request: AlertWatcherConfigRequest):
        updates: dict[str, str] = {}
        if request.whatsapp_enabled is not None:
            updates["whatsapp_enabled"] = "true" if request.whatsapp_enabled else "false"
        if request.gmail_enabled is not None:
            updates["gmail_enabled"] = "true" if request.gmail_enabled else "false"
        if request.gmail_primary_only is not None:
            updates["gmail_primary_only"] = "true" if request.gmail_primary_only else "false"
        if request.win_toast_enabled is not None:
            updates["win_toast_enabled"] = "true" if request.win_toast_enabled else "false"
        if request.gmail_email is not None:
            updates["gmail_email"] = request.gmail_email.strip()
        if request.gmail_app_password is not None:
            updates["gmail_app_password"] = request.gmail_app_password.strip().replace(" ", "")
        if updates:
            alert_hub.set_config_values(updates)
        return alert_manager.watcher_status()

    @app.post("/alerts/watchers/check")
    def check_alert_watchers_now():
        new_items = alert_manager.check_once(force=True)
        return {"new_alerts": new_items, "status": alert_manager.watcher_status()}

    @app.post("/alerts/gmail/oauth")
    def connect_gmail_oauth():
        try:
            res = alert_manager.gmail_watcher.start_oauth_flow()
            return {**res, "status": alert_manager.watcher_status()}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Gmail OAuth error: {exc}") from exc

    @app.post("/alerts/test")
    def send_test_alert(request: AlertTestRequest):
        import time as _t

        item = alert_hub.ingest_alert(
            source=request.source,
            external_id=f"test:{request.source}:{int(_t.time() * 1000)}",
            sender=request.sender,
            title=request.title,
            body=request.body,
        )
        return {"alert": item, "unread_count": alert_hub.unread_count()}

    dist_dir = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")

    return app


app = create_app()
