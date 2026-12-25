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

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import APIError
from pydantic import BaseModel, Field

from backend.agent.controller import AgentController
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
    message: str = Field(min_length=1, max_length=2000)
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
    registry = ToolRegistry(db)
    controller = AgentController(
        llm=llm,
        conversations=conversations,
        long_term_memory=long_term_memory,
        task_memory=task_memory,
        registry=registry,
        router=router,
    )
    scheduler = ReminderScheduler(db=db)
    transcriber = VoiceTranscriber()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if enable_scheduler:
            scheduler.start()
            transcriber.prewarm_async()
        try:
            yield
        finally:
            if enable_scheduler:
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
        return {"paused": True}

    @app.post("/agent/resume")
    def resume_agent():
        scheduler.paused = False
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

    dist_dir = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")

    return app


app = create_app()
