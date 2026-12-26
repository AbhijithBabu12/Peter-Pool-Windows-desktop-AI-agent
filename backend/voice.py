from __future__ import annotations

import io
import math
import struct
import threading
import wave
from typing import Any

from openai import OpenAI

from backend.config import get_settings

GROQ_WHISPER_URL = "https://api.groq.com/openai/v1"
GROQ_WHISPER_MODEL = "whisper-large-v3-turbo"
_SILENCE_ARTIFACTS = frozenset({
    "thank you.",
    "thank you",
    "thanks for watching.",
    "thanks for watching",
    "thank you for watching.",
    "thank you for watching",
    "you",
    "you.",
    "bye.",
    "bye",
    "hey peter",
    "hey peter.",
    "peter pool",
    "peter pool.",
    "hey jarvis",
    "hey jarvis.",
    "subtitles by",
    "amara.org",
    "...",
})


def _analyze_wav(wav_bytes: bytes) -> tuple[float, float] | None:
    """Return (duration_sec, rms) for standard 16-bit mono/stereo WAV payloads, or None."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            width = wf.getsampwidth()
            if rate <= 0 or width != 2 or frames <= 0:
                return None
            raw = wf.readframes(frames)
        count = len(raw) // 2
        if count == 0:
            return (0.0, 0.0)
        samples = struct.unpack(f"<{count}h", raw[: count * 2])
        mean_sq = sum(s * s for s in samples) / count
        return (frames / rate, math.sqrt(mean_sq))
    except Exception:
        return None


def build_voice_prompt(extra: str | None = None) -> str:
    """Build domain vocabulary hints (apps, profiles, projects) to steer Whisper accuracy."""
    terms = [
        "Peter Pool",
        "Chrome",
        "Brave",
        "Spotify",
        "WhatsApp",
        "YouTube",
        "Notepad",
        "VS Code",
        "Calculator",
        "File Explorer",
        "Kakarot",
        "Abhijith",
        "pause",
        "resume",
        "volume up",
        "volume down",
        "remind me",
        "read screen",
        "delete message",
        "videos folder",
        "downloads folder",
    ]
    try:
        from backend.tools.applications import list_chrome_profiles

        for item in list_chrome_profiles()[:10]:
            name = (item.get("name") or "").strip()
            if name and name not in terms:
                terms.append(name)
    except Exception:
        pass
    if extra and extra.strip():
        terms.append(extra.strip())
    return "Voice commands for desktop assistant: " + ", ".join(terms) + "."


class VoiceTranscriber:
    """Fast cloud-first (Groq Whisper) speech-to-text with local faster-whisper fallback."""

    def __init__(
        self,
        model_size: str = "tiny.en",
        groq_api_keys: list[str] | None = None,
        allow_cloud: bool = True,
    ) -> None:
        self.model_size = model_size
        self.allow_cloud = allow_cloud
        self._explicit_keys = groq_api_keys
        self._clients: dict[str, OpenAI] = {}
        self._model: Any = None
        self._lock = threading.Lock()
        self._prewarming = False

    def _resolve_groq_keys(self) -> list[str]:
        if not self.allow_cloud:
            return []
        if self._explicit_keys is not None:
            return [k.strip() for k in self._explicit_keys if k and k.strip()]
        cfg = get_settings()
        candidates = cfg.resolved_groq_keys()
        if "groq.com" in cfg.smart_llm_url.lower() and cfg.smart_llm_api_key.strip():
            candidates.append(cfg.smart_llm_api_key.strip())
        deduped: list[str] = []
        for key in candidates:
            if key and key not in deduped:
                deduped.append(key)
        return deduped

    def _get_groq_client(self, api_key: str, timeout: float) -> OpenAI:
        client = self._clients.get(api_key)
        if client is None:
            client = OpenAI(
                api_key=api_key,
                base_url=GROQ_WHISPER_URL,
                timeout=timeout,
                max_retries=0,
            )
            self._clients[api_key] = client
        return client

    def _get_model(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from faster_whisper import WhisperModel

                    self._model = WhisperModel(
                        self.model_size,
                        device="cpu",
                        compute_type="int8",
                    )
        return self._model

    def prewarm_async(self) -> None:
        """Warm local fallback weights in background only if no Groq Whisper key is configured."""
        if self._resolve_groq_keys() or self._model is not None or self._prewarming:
            return
        self._prewarming = True

        def _warm() -> None:
            try:
                self._get_model()
            except Exception:
                pass
            finally:
                self._prewarming = False

        threading.Thread(target=_warm, name="voice-prewarm", daemon=True).start()

    def _segments_look_like_noise(self, segments: Any) -> bool:
        """Return True if Whisper segment confidence indicates silence / hallucinated noise."""
        seg_list = list(segments or [])
        if not seg_list:
            return False
        for seg in seg_list:
            no_sp = seg.get("no_speech_prob", 0.0) if isinstance(seg, dict) else getattr(seg, "no_speech_prob", 0.0)
            avg_lp = seg.get("avg_logprob", 0.0) if isinstance(seg, dict) else getattr(seg, "avg_logprob", 0.0)
            if float(no_sp or 0.0) <= 0.60 and float(avg_lp or 0.0) >= -1.02:
                return False
        return True

    def _transcribe_groq(self, wav_bytes: bytes, prompt: str, fast: bool) -> str | None:
        keys = self._resolve_groq_keys()
        if not keys:
            return None
        timeout = 4.5 if fast else 15.0
        for key in keys:
            try:
                client = self._get_groq_client(key, timeout=timeout)
                resp = client.audio.transcriptions.create(
                    model=GROQ_WHISPER_MODEL,
                    file=("voice.wav", wav_bytes, "audio/wav"),
                    language="en",
                    prompt=prompt,
                    temperature=0.0,
                    response_format="verbose_json",
                    timeout=timeout,
                )
                segments = getattr(resp, "segments", None)
                if segments and self._segments_look_like_noise(segments):
                    return ""
                return (getattr(resp, "text", "") or "").strip()
            except Exception:
                continue
        return None

    def _transcribe_local(self, wav_bytes: bytes, prompt: str) -> str:
        model = self._get_model()
        segments, _info = model.transcribe(
            io.BytesIO(wav_bytes),
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
            no_speech_threshold=0.55,
            log_prob_threshold=-0.95,
            initial_prompt=prompt,
        )
        valid: list[str] = []
        for seg in segments:
            no_sp = getattr(seg, "no_speech_prob", 0.0)
            avg_lp = getattr(seg, "avg_logprob", 0.0)
            if no_sp <= 0.58 and avg_lp >= -1.0 and seg.text.strip():
                valid.append(seg.text.strip())
        return " ".join(valid).strip()

    def transcribe_wav_bytes(
        self,
        wav_bytes: bytes,
        prompt: str | None = None,
        fast: bool = False,
    ) -> str:
        if not wav_bytes:
            raise ValueError("Audio payload is empty.")

        stats = _analyze_wav(wav_bytes)
        if stats is not None:
            duration, rms = stats
            if duration < 0.20 or rms < 55.0:
                return ""

        hint = build_voice_prompt(prompt)
        text = self._transcribe_groq(wav_bytes, hint, fast=fast)
        if text is None:
            # During live interim partials, skip cold-loading CTranslate2 if not warm yet.
            if fast and self._model is None:
                return ""
            text = self._transcribe_local(wav_bytes, hint)

        cleaned = text.strip()
        lowered = cleaned.lower()
        if lowered in _SILENCE_ARTIFACTS or lowered.startswith("voice commands for desktop assistant"):
            return ""
        return cleaned


class VoiceActivityDetector:
    """Adaptive RMS voice-activity detector for automatic end-of-utterance stop."""

    def __init__(
        self,
        start_ts: float,
        sample_rate: int = 16000,
        base_threshold: float = 320.0,
        silence_seconds: float = 0.95,
        min_speech_seconds: float = 0.12,
        no_speech_timeout: float = 4.5,
    ) -> None:
        self.start_ts = start_ts
        self.sample_rate = sample_rate
        self.base_threshold = base_threshold
        self.silence_seconds = silence_seconds
        self.min_speech_seconds = min_speech_seconds
        self.no_speech_timeout = no_speech_timeout
        self.noise_floor: float = 180.0
        self._calib_samples: int = 0
        self.speech_started: bool = False
        self.speech_seconds: float = 0.0
        self.last_speech_ts: float | None = None

    def process_rms(self, rms: float, chunk_seconds: float, now: float) -> str:
        if chunk_seconds <= 0:
            return "idle"
        if now - self.start_ts < 0.22 and not self.speech_started:
            clamped = max(60.0, min(2600.0, rms))
            if self._calib_samples == 0:
                self.noise_floor = clamped
            else:
                self.noise_floor = self.noise_floor * 0.65 + clamped * 0.35
            self._calib_samples += 1
            return "idle"

        threshold = max(self.base_threshold, self.noise_floor * 2.35)
        if rms >= threshold:
            self.speech_started = True
            self.speech_seconds += chunk_seconds
            self.last_speech_ts = now
            return "speech"

        if not self.speech_started:
            self.noise_floor = max(60.0, min(2600.0, self.noise_floor * 0.90 + rms * 0.10))
            if now - self.start_ts >= self.no_speech_timeout:
                return "timeout"
            return "idle"

        if (
            self.last_speech_ts is not None
            and self.speech_seconds >= self.min_speech_seconds
            and (now - self.last_speech_ts) >= self.silence_seconds
        ):
            return "stop_silence"
        return "silence"

    def process_chunk(self, chunk: Any, now: float) -> str:
        size = int(getattr(chunk, "size", 0))
        if size <= 0:
            return "idle"
        import numpy as np

        rms = float(np.sqrt(np.mean(np.square(chunk.astype(np.float32)))))
        chunk_seconds = float(chunk.shape[0]) / float(self.sample_rate)
        return self.process_rms(rms=rms, chunk_seconds=chunk_seconds, now=now)

