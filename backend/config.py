from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mobile_llm_url: str = Field(
        default="http://10.79.224.1:8080/v1",
        alias="MOBILE_LLM_URL",
    )
    mobile_llm_model: str = Field(
        default="/data/data/com.termux/files/home/models/qwen2.5-1.5b-q4_k_m.gguf",
        alias="MOBILE_LLM_MODEL",
    )
    mobile_llm_timeout: float = Field(default=180.0, alias="MOBILE_LLM_TIMEOUT")

    smart_llm_url: str = Field(default="", alias="SMART_LLM_URL")
    smart_llm_model: str = Field(default="", alias="SMART_LLM_MODEL")
    smart_llm_api_key: str = Field(default="", alias="SMART_LLM_API_KEY")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    google_ai_studio_api_key: str = Field(default="", alias="GOOGLE_AI_STUDIO_API_KEY")
    google_ai_studio_api_key2: str = Field(default="", alias="GOOGLE_AI_STUDIO_API_KEY2")
    google_ai_studio_api_key3: str = Field(default="", alias="GOOGLE_AI_STUDIO_API_KEY3")
    google_ai_studio_api_key_2: str = Field(default="", alias="GOOGLE_AI_STUDIO_API_KEY_2")
    google_ai_studio_api_key_3: str = Field(default="", alias="GOOGLE_AI_STUDIO_API_KEY_3")
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_api_key_2: str = Field(default="", alias="GROQ_API_KEY_2")
    groq_api_key_3: str = Field(default="", alias="GROQ_API_KEY_3")

    db_path: str = Field(default="data/agent.db", alias="DB_PATH")
    allowed_directories: str = Field(
        default="workspace",
        alias="ALLOWED_DIRECTORIES",
    )
    history_window: int = Field(default=8, ge=1, le=30, alias="HISTORY_WINDOW")

    # Optional Alert Hub watchers (WhatsApp & Gmail)
    gmail_email: str = Field(default="", alias="GMAIL_EMAIL")
    gmail_app_password: str = Field(default="", alias="GMAIL_APP_PASSWORD")
    gmail_oauth_credentials_path: str = Field(
        default="data/gmail_credentials.json",
        alias="GMAIL_OAUTH_CREDENTIALS_PATH",
    )
    gmail_oauth_token_path: str = Field(
        default="data/gmail_token.json",
        alias="GMAIL_OAUTH_TOKEN_PATH",
    )
    whatsapp_alerts_enabled: bool = Field(default=True, alias="WHATSAPP_ALERTS_ENABLED")
    gmail_alerts_enabled: bool = Field(default=True, alias="GMAIL_ALERTS_ENABLED")
    gmail_primary_only: bool = Field(default=True, alias="GMAIL_PRIMARY_ONLY")
    win_toast_alerts_enabled: bool = Field(default=True, alias="WIN_TOAST_ALERTS_ENABLED")

    # Hands-free wake word, mic quality & neural TTS
    wake_word_enabled: bool = Field(default=False, alias="WAKE_WORD_ENABLED")
    wake_whisper_model: str = Field(default="base.en", alias="WAKE_WHISPER_MODEL")
    stt_model: str = Field(default="whisper-large-v3", alias="STT_MODEL")
    gemini_audio_fallback: bool = Field(default=True, alias="GEMINI_AUDIO_FALLBACK")
    ocr_model: str = Field(default="gemini-3-flash-preview", alias="OCR_MODEL")
    tts_voice: str = Field(default="en-US-AndrewNeural", alias="TTS_VOICE")

    def resolved_groq_keys(self) -> list[str]:
        """Return deduplicated non-empty Groq API keys in priority order."""
        out: list[str] = []
        for raw in (self.groq_api_key, self.groq_api_key_2, self.groq_api_key_3):
            k = raw.strip()
            if k and k not in out:
                out.append(k)
        return out

    def resolved_gemini_keys(self) -> list[str]:
        """Return deduplicated non-empty Google AI Studio / Gemini keys in priority order."""
        out: list[str] = []
        for raw in (
            self.google_ai_studio_api_key,
            self.google_ai_studio_api_key2,
            self.google_ai_studio_api_key_2,
            self.google_ai_studio_api_key3,
            self.google_ai_studio_api_key_3,
            self.gemini_api_key,
        ):
            k = raw.strip()
            if k and k not in out:
                out.append(k)
        return out

    def resolved_db_path(self) -> Path:
        path = Path(self.db_path)
        return path if path.is_absolute() else PROJECT_ROOT / path

    def resolved_allowed_dirs(self) -> list[Path]:
        dirs: list[Path] = []
        for raw in self.allowed_directories.split(","):
            item = raw.strip()
            if not item:
                continue
            path = Path(item)
            resolved = (path if path.is_absolute() else PROJECT_ROOT / path).resolve()
            dirs.append(resolved)
        if not dirs:
            dirs.append((PROJECT_ROOT / "workspace").resolve())
        return dirs


@lru_cache
def get_settings() -> Settings:
    return Settings()
