from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.agent.validator import extract_json_object, validate_plan
from backend.config import Settings, get_settings
from backend.database.db import Database
from backend.main import create_app
from backend.scheduler import ReminderScheduler
from backend.tools import files, keyboard, reminders
from backend.tools.registry import ToolRegistry
from tests.conftest import FakeMobileLLM


def test_voice_transcribe_endpoint(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    app.state.transcriber.transcribe_wav_bytes = lambda data: f"heard {len(data)} bytes"
    client = TestClient(app)

    resp = client.post(
        "/voice/transcribe",
        files={"audio": ("test.wav", b"RIFF1234WAVE", "audio/wav")},
    )
    assert resp.status_code == 200
    assert resp.json()["text"] == "heard 12 bytes"


def _make_pcm_wav(amplitude: int, duration_sec: float = 0.5, sample_rate: int = 16000) -> bytes:
    import io
    import struct
    import wave

    count = int(sample_rate * duration_sec)
    samples = [amplitude if i % 2 == 0 else -amplitude for i in range(count)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{count}h", *samples))
    return buf.getvalue()


def test_voice_transcriber_groq_failover_fallback_and_silence_guard(monkeypatch):
    from types import SimpleNamespace
    from backend.voice import VoiceTranscriber

    silent_wav = _make_pcm_wav(amplitude=10, duration_sec=0.5)
    speech_wav = _make_pcm_wav(amplitude=1800, duration_sec=0.5)

    calls: list[tuple[str, dict]] = []

    class FakeAudioTranscriptions:
        def __init__(self, key: str) -> None:
            self.key = key

        def create(self, **kwargs):
            calls.append((self.key, kwargs))
            if self.key == "bad-key":
                raise RuntimeError("rate limited")
            return SimpleNamespace(text="open chrome Mclovin profile")

    vt = VoiceTranscriber(groq_api_keys=["bad-key", "good-key"])
    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=FakeAudioTranscriptions(key))
        ),
    )

    # Near-silent clip skips API/model entirely
    assert vt.transcribe_wav_bytes(silent_wav) == ""
    assert calls == []

    # Speech fails over from bad-key to good-key with domain hints + turbo model
    text = vt.transcribe_wav_bytes(speech_wav)
    assert text == "open chrome Mclovin profile"
    assert [c[0] for c in calls] == ["bad-key", "good-key"]
    assert calls[1][1]["model"] == "whisper-large-v3-turbo"
    assert calls[1][1]["language"] == "en"
    assert "Peter Pool" in calls[1][1]["prompt"]

    # Fast partial mode skips cold local model load if cloud fails; final mode falls back to local
    vt_down = VoiceTranscriber(groq_api_keys=["bad-key"])
    monkeypatch.setattr(
        vt_down,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=FakeAudioTranscriptions(key))
        ),
    )
    local_calls: list[str] = []
    monkeypatch.setattr(vt_down, "_transcribe_local", lambda wav, prompt: (local_calls.append(prompt) or "local fallback"))
    assert vt_down.transcribe_wav_bytes(speech_wav, fast=True) == ""
    assert local_calls == []
    assert vt_down.transcribe_wav_bytes(speech_wav, fast=False) == "local fallback"
    assert len(local_calls) == 1


def test_voice_transcribe_fast_query_param(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)

    seen: list[bool] = []
    app.state.transcriber.transcribe_wav_bytes = lambda data, fast=False: (
        seen.append(fast) or ("live partial" if fast else "final text")
    )
    client = TestClient(app)

    r_fast = client.post(
        "/voice/transcribe?fast=true",
        files={"audio": ("partial.wav", b"RIFF1234WAVE", "audio/wav")},
    )
    assert r_fast.status_code == 200
    assert r_fast.json()["text"] == "live partial"
    assert seen == [True]


def test_voice_activity_detector_auto_stop_and_timeout():
    from backend.voice import VoiceActivityDetector

    # Initial silence -> timeout after 4.5s without speech
    vad_quiet = VoiceActivityDetector(start_ts=0.0)
    assert vad_quiet.process_rms(rms=60.0, chunk_seconds=0.1, now=0.1) == "idle"
    assert vad_quiet.process_rms(rms=60.0, chunk_seconds=0.1, now=4.6) == "timeout"

    # Brief tap (<0.12s) does not prematurely trigger stop_silence
    vad_tap = VoiceActivityDetector(start_ts=0.0)
    assert vad_tap.process_rms(rms=900.0, chunk_seconds=0.05, now=0.5) == "speech"
    assert vad_tap.process_rms(rms=50.0, chunk_seconds=0.1, now=2.0) == "silence"

    # Real utterance -> trailing silence triggers stop_silence after 0.95s
    vad = VoiceActivityDetector(start_ts=0.0)
    assert vad.process_rms(rms=80.0, chunk_seconds=0.1, now=0.1) == "idle"
    assert vad.process_rms(rms=1200.0, chunk_seconds=0.15, now=0.5) == "speech"
    assert vad.process_rms(rms=1100.0, chunk_seconds=0.15, now=0.8) == "speech"
    assert vad.process_rms(rms=70.0, chunk_seconds=0.1, now=1.4) == "silence"
    assert vad.process_rms(rms=70.0, chunk_seconds=0.1, now=1.8) == "stop_silence"


def test_clean_text_for_speech_and_neural_speaker_stop():
    from backend.tts import NeuralSpeaker, clean_text_for_speech

    cleaned = clean_text_for_speech("**Hello** check https://example.com/watch?v=1 `code` now")
    assert cleaned == "Hello check that link code now"

    events = []
    speaker = NeuralSpeaker(on_state_change=lambda speaking, mid: events.append((speaking, mid)))
    speaker.is_speaking = True
    speaker.current_msg_id = "m-1"
    speaker.stop()
    assert speaker.is_speaking is False
    assert speaker._stop_event.is_set()
    assert events[-1] == (False, None)


def test_voice_speak_endpoint_returns_mp3(isolated_env, monkeypatch):
    import backend.tts as tts_mod

    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    client = TestClient(app)

    monkeypatch.setattr(tts_mod, "synthesize_edge_mp3", lambda text, voice=tts_mod.DEFAULT_EDGE_VOICE: b"ID3-TEST-MP3")

    res = client.post("/voice/speak", json={"text": "Hello Abhijith, battery is at 90 percent."})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("audio/mpeg")
    assert res.content == b"ID3-TEST-MP3"

    bad = client.post("/voice/speak", json={"text": "   **   "})
    assert bad.status_code == 422


def test_wake_phrase_matching_variants():
    from backend.wake_word import matches_wake_phrase

    assert matches_wake_phrase("Hey Peter, open Spotify") == "hey peter"
    assert matches_wake_phrase("Hi Peter, open Spotify") == "hi peter"
    assert matches_wake_phrase("hi, peter!") == "hi, peter"
    assert matches_wake_phrase("High Peter check battery") == "high peter"
    assert matches_wake_phrase("Hi Pete what time is it") == "hey peter"
    assert matches_wake_phrase("hey peter!") == "hey peter"
    assert matches_wake_phrase("A Peter, what time is it") == "hey peter"
    assert matches_wake_phrase("Peter Pool check my mail") == "peter pool"
    assert matches_wake_phrase("Hey Jarvis play music") == "hey jarvis"
    assert matches_wake_phrase("Open notepad and write notes") is None
    assert matches_wake_phrase("Say hello to Peter tomorrow") is None


def test_wake_word_listener_barge_in_and_echo_grace():
    import numpy as np
    from backend.wake_word import WakeWordListener

    wakes = []
    barges = []
    speaking = {"active": True, "started_at": 100.0}

    listener = WakeWordListener(
        on_wake=wakes.append,
        on_barge_in=barges.append,
        is_tts_speaking=lambda: speaking["active"],
        tts_started_at=lambda: speaking["started_at"],
    )
    listener.enabled = True

    loud_chunk = np.full((1280,), 2200, dtype=np.int16)

    # Inside 380ms echo grace period -> ignored so TTS speaker doesn't interrupt itself
    listener._process_chunk(loud_chunk, 100.15)
    listener._process_chunk(loud_chunk, 100.25)
    assert barges == []

    # After grace period -> 3 loud speech chunks trigger barge-in with seed frames
    listener._process_chunk(loud_chunk, 100.50)
    listener._process_chunk(loud_chunk, 100.58)
    listener._process_chunk(loud_chunk, 100.66)
    assert len(barges) == 1
    assert len(barges[0]) == 3

    # Paused state ignores audio completely
    listener.pause_for_capture()
    listener._process_chunk(loud_chunk, 100.90)
    listener._process_chunk(loud_chunk, 100.98)
    assert len(barges) == 1


def test_wake_word_calibrates_high_noise_floor_and_ignores_hum():
    import numpy as np
    from backend.wake_word import WakeWordListener

    spot_calls = []
    listener = WakeWordListener(on_wake=lambda p: None)
    listener.enabled = True
    listener._check_hey_peter_async = lambda snap: spot_calls.append(len(snap))

    # Simulate a noisy laptop mic with ~700 RMS steady room hum
    hum_chunk = np.full((1280,), 700, dtype=np.int16)
    for i in range(25):
        listener._process_chunk(hum_chunk, 10.0 + i * 0.08)

    assert listener._ambient_rms >= 600.0
    assert listener._speech_frames == 0
    assert spot_calls == []


def test_voice_vad_calibrates_noisy_mic_and_rejects_whisper_hallucinations(monkeypatch):
    import io
    import wave
    import numpy as np
    from types import SimpleNamespace
    from backend.voice import VoiceActivityDetector, VoiceTranscriber

    # 1. Noisy mic calibration at ~700 RMS should never trigger phantom speech
    vad = VoiceActivityDetector(start_ts=0.0, base_threshold=460.0)
    assert vad.process_rms(rms=700.0, chunk_seconds=0.1, now=0.05) == "idle"
    assert vad.process_rms(rms=720.0, chunk_seconds=0.1, now=0.15) == "idle"
    assert vad.process_rms(rms=710.0, chunk_seconds=0.1, now=0.35) == "idle"
    assert vad.speech_started is False

    # 2. Whisper verbose_json low-confidence / high no_speech_prob hallucination is dropped
    t = np.linspace(0, 0.5, 8000, endpoint=False)
    samples = (1200 * np.sin(2 * np.pi * 220 * t)).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(samples.tobytes())
    wav_bytes = buf.getvalue()

    class HallucinatingTranscriptions:
        def create(self, **_kwargs):
            return SimpleNamespace(
                text="Hey Peter, open Chrome",
                segments=[{"no_speech_prob": 0.86, "avg_logprob": -1.35}],
            )

    vt = VoiceTranscriber(groq_api_keys=["fake-key"])
    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=HallucinatingTranscriptions())
        ),
    )
    assert vt.transcribe_wav_bytes(wav_bytes) == ""

    # 3. Direct silence artifact phrase ("Hey Peter.") is suppressed even without segments
    class ArtifactTranscriptions:
        def create(self, **_kwargs):
            return SimpleNamespace(text="Hey Peter.")

    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=ArtifactTranscriptions())
        ),
    )
    assert vt.transcribe_wav_bytes(wav_bytes) == ""


def test_wake_word_stop_during_boot_releases_mic_and_caps_ambient():
    import numpy as np
    from backend.wake_word import WakeWordListener

    listener = WakeWordListener(on_wake=lambda _p: None)
    listener.enabled = True

    # Even if loud 2500-RMS chunks arrive during initial calibration, ambient caps cleanly at <=950
    loud = np.full((1280,), 2500, dtype=np.int16)
    for i in range(12):
        listener._process_chunk(loud, 1.0 + i * 0.08)
    assert listener._ambient_rms <= 950.0

    # Simulating stop() called mid-init: start() must NOT open an InputStream once stopped
    listener._init_openwakeword = lambda: listener.stop()
    assert listener.start() is False
    assert listener.enabled is False
    assert listener._stream is None


def test_voice_presets_endpoint_and_wake_default_off(isolated_env):
    _, workspace, db_path = isolated_env
    settings = Settings(DB_PATH=str(db_path), ALLOWED_DIRECTORIES=str(workspace))
    assert settings.wake_word_enabled is False

    app = create_app(settings=settings, llm_client=FakeMobileLLM([]), enable_scheduler=False)
    client = TestClient(app)
    res = client.get("/voice/voices")
    assert res.status_code == 200
    data = res.json()
    ids = [v["id"] for v in data["voices"]]
    assert "en-US-AndrewNeural" in ids
    assert "en-GB-OliverNeural" in ids
    assert data["default_voice"] == "en-US-AndrewNeural"


def test_soft_wake_chime_amplitude_and_punch_hole_wake_indicator():
    import numpy as np
    from backend.tts import build_soft_wake_chime_pcm
    from dynamic_island_win32 import NativeDynamicIsland

    # Soft wake chime: smooth fade-in/out to 0 at ends (zero click) and low <=4% peak volume
    pcm = build_soft_wake_chime_pcm(sample_rate=44100, channels=2)
    assert pcm.ndim == 2 and pcm.shape[1] == 2
    assert int(np.max(np.abs(pcm))) <= 1400
    assert int(np.max(np.abs(pcm[:8]))) <= 20
    assert int(np.max(np.abs(pcm[-8:]))) <= 20

    # Punch-Hole accepts wake_enabled + right-click on_wake_toggle callback cleanly
    toggled = []
    island = NativeDynamicIsland(
        on_wake_toggle=lambda: toggled.append(True),
        wake_enabled=True,
    )
    island.set_compact(True, animate=False)
    assert island.compact is True
    assert island.wake_enabled is True
    island._render_bitmap()
    assert list(island._hit_boxes.keys()) == ["logo"]


def test_wasapi_resample_and_wake_hangover_quiet_bluetooth():
    import numpy as np
    from backend.wake_word import WakeWordListener, resample_mono_to_16k

    # 1. Exact 48kHz -> 16kHz (3:1) and 44.1kHz -> 16kHz resampling
    src_48 = np.full((4800,), 1000, dtype=np.int16)
    out_48 = resample_mono_to_16k(src_48, 48000)
    assert out_48.shape == (1600,) and int(out_48[0]) == 1000

    src_44 = np.full((4410,), 800, dtype=np.int16)
    out_44 = resample_mono_to_16k(src_44, 44100)
    assert out_44.shape == (1600,) and abs(int(out_44[0]) - 800) <= 2

    # 2. Quiet Bluetooth mic (~60 RMS) + 1-frame consonant gap retains speech_frames via hangover
    spot_calls = []
    listener = WakeWordListener(on_wake=lambda _p: None)
    listener.enabled = True
    listener._check_hey_peter_async = lambda snap: spot_calls.append(len(snap))

    quiet = np.full((1280,), 62, dtype=np.int16)
    for i in range(10):
        listener._process_chunk(quiet, 1.0 + i * 0.08)
    assert 40.0 <= listener._ambient_rms <= 80.0

    speech = np.full((1280,), 650, dtype=np.int16)
    dip = np.full((1280,), 70, dtype=np.int16)
    listener._process_chunk(speech, 2.0)
    listener._process_chunk(speech, 2.08)
    listener._process_chunk(dip, 2.16)  # 80ms consonant dip does not reset speech_frames
    assert listener._speech_frames == 2
    listener._process_chunk(speech, 2.24)
    listener._process_chunk(dip, 2.32)
    listener._process_chunk(dip, 2.40)
    listener._process_chunk(dip, 2.48)  # End of utterance -> triggers spotter
    assert len(spot_calls) == 1


def test_enhance_wav_and_accurate_stt_cascade(monkeypatch):
    import io
    import wave
    from types import SimpleNamespace
    import numpy as np
    import backend.voice as voice_mod
    from backend.voice import VoiceTranscriber, _analyze_wav, enhance_wav_for_stt

    # 1. DSP enhancement removes DC + 1s dead silence and boosts quiet 180-RMS speech
    sr = 16000
    quiet_sil = np.zeros((16000,), dtype=np.int16)
    t = np.linspace(0, 0.5, 8000, endpoint=False)
    quiet_voice = (240 * np.sin(2 * np.pi * 300 * t) + 120).astype(np.int16)
    raw = np.concatenate([quiet_sil, quiet_voice, quiet_sil])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(raw.tobytes())
    raw_wav = buf.getvalue()

    raw_dur, raw_rms = _analyze_wav(raw_wav)
    enhanced_wav = enhance_wav_for_stt(raw_wav)
    enh_dur, enh_rms = _analyze_wav(enhanced_wav)
    assert enh_dur < raw_dur  # Leading/trailing dead silence trimmed
    assert enh_rms > raw_rms * 3.0  # Auto-gain lifted quiet speech cleanly

    # 2. Config defaults: whisper-large-v3, base.en wake spotter, gemini fallback
    cfg = Settings(_env_file=None, GROQ_API_KEY="gk", GOOGLE_AI_STUDIO_API_KEY="gmk")
    assert cfg.stt_model == "whisper-large-v3"
    assert cfg.wake_whisper_model == "base.en"
    assert cfg.gemini_audio_fallback is True

    # 3. VoiceTranscriber resolves Gemini keys and uses whisper-large-v3 for final, turbo for fast
    monkeypatch.setattr(voice_mod, "get_settings", lambda: cfg)
    vt = VoiceTranscriber(groq_model="whisper-large-v3", allow_gemini_audio=True)
    assert vt._resolve_gemini_keys() == ["gmk"]
    monkeypatch.setattr(vt, "_resolve_groq_keys", lambda: ["g-key"])

    seen_models: list[str] = []

    class FakeAudio:
        def create(self, **kwargs):
            seen_models.append(kwargs["model"])
            return SimpleNamespace(text="open spotify")

    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(audio=SimpleNamespace(transcriptions=FakeAudio())),
    )
    assert vt.transcribe_wav_bytes(enhanced_wav, fast=True) == "open spotify"
    assert vt.transcribe_wav_bytes(enhanced_wav, fast=False) == "open spotify"
    assert seen_models == ["whisper-large-v3-turbo", "whisper-large-v3"]

    # When Groq fails, Gemini Audio fallback transcribes the WAV cleanly
    class BrokenAudio:
        def create(self, **kwargs):
            raise RuntimeError("groq down")

    monkeypatch.setattr(
        vt,
        "_get_groq_client",
        lambda key, timeout: SimpleNamespace(audio=SimpleNamespace(transcriptions=BrokenAudio())),
    )
    monkeypatch.setattr(
        voice_mod.httpx,
        "post",
        lambda url, json=None, timeout=None: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"candidates": [{"content": {"parts": [{"text": "play runaway"}]}}]},
        ),
    )
    assert vt.transcribe_wav_bytes(enhanced_wav, fast=False) == "play runaway"
