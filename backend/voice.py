from __future__ import annotations

import base64
import io
import math
import struct
import threading
import wave
from typing import Any

import httpx
import numpy as np
from openai import OpenAI

from backend.config import get_settings

GROQ_WHISPER_URL = "https://api.groq.com/openai/v1"
GROQ_WHISPER_MODEL = "whisper-large-v3-turbo"
GROQ_WHISPER_ACCURATE_MODEL = "whisper-large-v3"
GEMINI_AUDIO_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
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


def enhance_wav_for_stt(wav_bytes: bytes, target_rms: float = 3400.0, max_gain: float = 6.0) -> bytes:
    """Clean 16-bit WAV audio: DC remove, 85Hz high-pass fan filter, margin trim & soft AGC."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            ch = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            nframes = wf.getnframes()
            if width != 2 or rate <= 0 or nframes <= 0:
                return wav_bytes
            raw = wf.readframes(nframes)
    except Exception:
        return wav_bytes

    pcm = np.frombuffer(raw, dtype=np.int16)
    if pcm.size == 0:
        return wav_bytes
    if ch > 1:
        pcm = pcm[: (pcm.size // ch) * ch].reshape(-1, ch).mean(axis=1).astype(np.int16)

    x = pcm.astype(np.float32)
    x -= float(np.mean(x))

    # 1st-order ~85Hz high-pass filter removes fan/AC hum & mic handling thumps cleanly
    rc = 1.0 / (2.0 * math.pi * 85.0)
    dt = 1.0 / float(rate)
    alpha = rc / (rc + dt)
    if x.size > 1:
        diffs = np.empty_like(x)
        diffs[0] = 0.0
        diffs[1:] = x[1:] - x[:-1]
        y = np.empty_like(x)
        acc = float(x[0])
        y[0] = acc
        # Fast inner pass (typically 8k-120k samples; <2ms)
        for i in range(1, x.size):
            acc = alpha * (acc + float(diffs[i]))
            y[i] = acc
        x = y

    # Trim dead leading/trailing silence while keeping generous margins
    win = max(1, int(rate * 0.02))
    n_wins = x.size // win
    if n_wins >= 20:
        frames = np.abs(x[: n_wins * win]).reshape(n_wins, win).mean(axis=1)
        noise_est = float(np.percentile(frames, 20))
        speech_thresh = max(75.0, noise_est * 2.15)
        active = np.flatnonzero(frames >= speech_thresh)
        if active.size > 0:
            pad_pre = int(round(0.20 / 0.02))
            pad_post = int(round(0.25 / 0.02))
            i0 = max(0, int(active[0]) - pad_pre) * win
            i1 = min(x.size, (int(active[-1]) + 1 + pad_post) * win)
            if (i1 - i0) >= int(rate * 0.28):
                x = x[i0:i1]

    rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
    if rms > 25.0:
        gain = min(max_gain, max(1.0, target_rms / rms))
        x = x * gain

    # Soft-knee limiter above ~90% full scale avoids harsh clipping on plosives
    ceiling = 32767.0
    knee = ceiling * 0.90
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > knee:
        x = np.tanh(x / ceiling) * ceiling

    out_pcm = np.clip(np.round(x), -32767.0, 32767.0).astype(np.int16)
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(out_pcm.tobytes())
    return out.getvalue()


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
    """Cloud-first (Groq Whisper large-v3 / turbo + Gemini Audio) STT with local fallback."""

    def __init__(
        self,
        model_size: str = "tiny.en",
        groq_api_keys: list[str] | None = None,
        allow_cloud: bool = True,
        groq_model: str | None = None,
        allow_gemini_audio: bool | None = None,
    ) -> None:
        self.model_size = model_size
        self.allow_cloud = allow_cloud
        self._explicit_keys = groq_api_keys
        # Keep default explicit-key callers (including unit tests) deterministic on turbo unless overridden
        self.groq_model = groq_model or GROQ_WHISPER_MODEL
        self.allow_gemini_audio = (
            bool(allow_gemini_audio) if allow_gemini_audio is not None else (groq_api_keys is None)
        )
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

    def _resolve_gemini_keys(self) -> list[str]:
        if not self.allow_cloud or not self.allow_gemini_audio or self._explicit_keys is not None:
            return []
        return get_settings().resolved_gemini_keys()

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
        """Warm local fallback weights in background only if no cloud keys are configured."""
        if self._resolve_groq_keys() or self._resolve_gemini_keys() or self._model is not None or self._prewarming:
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
        primary_model = GROQ_WHISPER_MODEL if fast else self.groq_model
        models = [primary_model] if primary_model == GROQ_WHISPER_MODEL else [primary_model, GROQ_WHISPER_MODEL]

        for model_name in models:
            for key in keys:
                try:
                    client = self._get_groq_client(key, timeout=timeout)
                    resp = client.audio.transcriptions.create(
                        model=model_name,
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

    def _transcribe_gemini_audio(self, wav_bytes: bytes, prompt: str) -> str | None:
        keys = self._resolve_gemini_keys()
        if not keys:
            return None
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        payload = {
            "contents": [
                {
                    "parts": [
                        {
                            "text": (
                                "Transcribe the user's spoken English command verbatim as plain text only. "
                                "If there is only background noise/silence or unintelligible static, return an empty string. "
                                f"Vocabulary hints: {prompt}"
                            )
                        },
                        {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 200},
        }
        for key in keys:
            try:
                resp = httpx.post(
                    f"{GEMINI_AUDIO_URL}?key={key}",
                    json=payload,
                    timeout=12.0,
                )
                resp.raise_for_status()
                data = resp.json()
                parts = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [])
                )
                txt = " ".join(str(p.get("text") or "").strip() for p in parts).strip()
                return txt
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

        clean_wav = wav_bytes if fast else enhance_wav_for_stt(wav_bytes)
        hint = build_voice_prompt(prompt)
        text = self._transcribe_groq(clean_wav, hint, fast=fast)
        if text is None and not fast:
            text = self._transcribe_gemini_audio(clean_wav, hint)
        if text is None:
            # During live interim partials, skip cold-loading CTranslate2 if not warm yet.
            if fast and self._model is None:
                return ""
            text = self._transcribe_local(clean_wav, hint)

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
            clamped = max(40.0, min(2600.0, rms))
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
            self.noise_floor = max(40.0, min(2600.0, self.noise_floor * 0.90 + rms * 0.10))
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

        rms = float(np.sqrt(np.mean(np.square(chunk.astype(np.float32)))))
        chunk_seconds = float(chunk.shape[0]) / float(self.sample_rate)
        return self.process_rms(rms=rms, chunk_seconds=chunk_seconds, now=now)
