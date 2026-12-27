from __future__ import annotations

from collections import deque
import io
from pathlib import Path
import queue
import re
import threading
import time
import wave
from typing import Any, Callable

import numpy as np


WAKE_PHRASES = (
    "hey peter",
    "hey, peter",
    "hi peter",
    "hi, peter",
    "high peter",
    "hay peter",
    "ok peter",
    "okay peter",
    "peter pool",
    "hey peter pool",
    "hi peter pool",
    "hey jarvis",
    "hi jarvis",
    "jarvis",
)

CUSTOM_WAKE_DIR = Path(__file__).resolve().parent.parent / "data" / "wake_models"


def matches_wake_phrase(text: str) -> str | None:
    """Return matched wake phrase from a short offline transcript, or None."""
    cleaned = re.sub(r"[^a-z0-9\s,]", " ", (text or "").lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    for phrase in WAKE_PHRASES:
        if phrase in cleaned:
            return phrase
    # Handle slight phonetic variants of "Hey/Hi Peter" (e.g., "hi pete", "high peter", "a peter", "hi peta")
    if re.search(r"\b(?:hey|hi|high|hay|a|ok|okay)\s*,?\s*p(?:ee|e|i)?t(?:er|a|re|e)?\b", cleaned):
        return "hey peter"
    return None


def _pcm_to_wav_bytes(audio_int16: np.ndarray, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio_int16.astype(np.int16).tobytes())
    return buf.getvalue()


def list_input_devices() -> list[dict[str, str]]:
    """Return clean deduplicated active Windows microphone choices (Auto + WASAPI mics)."""
    choices: list[dict[str, str]] = [{"id": "", "label": "System Default (Auto)"}]
    try:
        import sounddevice as sd

        apis = {a["name"]: i for i, a in enumerate(sd.query_hostapis())}
        wasapi_idx = apis.get("Windows WASAPI")
        wdm_ks_idx = apis.get("Windows WDM-KS")
        seen_names: set[str] = set()
        # Show connected Windows WASAPI mics first, skip raw WDM-KS @System32 driver clutter
        scan_apis = (wasapi_idx,) if wasapi_idx is not None else (None,)
        for target_api in scan_apis:
            for dev in sd.query_devices():
                if dev["max_input_channels"] <= 0:
                    continue
                if target_api is not None and dev["hostapi"] != target_api:
                    continue
                if wdm_ks_idx is not None and dev["hostapi"] == wdm_ks_idx:
                    continue
                raw_name = str(dev.get("name") or "").strip()
                low = raw_name.lower()
                if (
                    not raw_name
                    or "@system32" in low
                    or "bthhfenum" in low
                    or "sound mapper" in low
                    or "primary sound" in low
                    or "stereo mix" in low
                    or "pc speaker" in low
                ):
                    continue
                if low in seen_names:
                    continue
                seen_names.add(low)
                choices.append({"id": raw_name, "label": raw_name})
    except Exception:
        pass
    return choices


def select_preferred_input_device(preferred_name: str = "") -> tuple[int | None, int]:
    """Prefer Windows WASAPI matching preferred_name (or default input) to avoid MME hangs."""
    try:
        import sounddevice as sd

        def_in = sd.query_devices(kind="input")
        target_name = (preferred_name or str(def_in.get("name") or "")).strip()
        apis = {a["name"]: i for i, a in enumerate(sd.query_hostapis())}
        wasapi_idx = apis.get("Windows WASAPI")

        def _match_in_api(host_idx: int | None, query: str) -> tuple[int | None, int] | None:
            if not query:
                return None
            q_low = query.lower()
            needle = query.split("(")[0].strip().lower()
            prefix = q_low[:18]
            for idx, dev in enumerate(sd.query_devices()):
                if host_idx is not None and dev["hostapi"] != host_idx:
                    continue
                if dev["max_input_channels"] <= 0:
                    continue
                dname = str(dev.get("name") or "").lower()
                if q_low == dname or (prefix and prefix in dname):
                    rate = int(round(float(dev.get("default_samplerate") or 16000)))
                    return idx, rate
            for idx, dev in enumerate(sd.query_devices()):
                if host_idx is not None and dev["hostapi"] != host_idx:
                    continue
                if dev["max_input_channels"] <= 0:
                    continue
                dname = str(dev.get("name") or "").lower()
                if needle and needle in dname:
                    rate = int(round(float(dev.get("default_samplerate") or 16000)))
                    return idx, rate
            return None

        if target_name:
            if wasapi_idx is not None:
                found = _match_in_api(wasapi_idx, target_name)
                if found is not None:
                    return found
            if preferred_name:
                found_any = _match_in_api(None, target_name)
                if found_any is not None:
                    return found_any

        rate = int(round(float(def_in.get("default_samplerate") or 16000)))
        return None, rate if rate > 0 else 16000
    except Exception:
        return None, 16000


def resample_mono_to_16k(mono: np.ndarray, src_rate: int) -> np.ndarray:
    """Convert mono int16 samples at src_rate cleanly down/up to 16000 Hz int16."""
    arr = np.asarray(mono, dtype=np.int16).reshape(-1)
    if arr.size == 0 or src_rate == 16000 or src_rate <= 0:
        return arr
    if src_rate % 16000 == 0:
        step = src_rate // 16000
        return arr[::step].copy()
    out_len = max(1, int(round(arr.size * 16000.0 / float(src_rate))))
    x_old = np.linspace(0.0, 1.0, arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
    resampled = np.interp(x_new, x_old, arr.astype(np.float32))
    return np.clip(resampled, -32768.0, 32767.0).astype(np.int16)


class WakeWordListener:
    """Lightweight offline wake-word ('Hey Peter' / 'Hi Peter' / 'Hey Jarvis') + TTS barge-in listener."""

    def __init__(
        self,
        on_wake: Callable[[str], None],
        on_barge_in: Callable[[list[np.ndarray]], None] | None = None,
        is_tts_speaking: Callable[[], bool] | None = None,
        tts_started_at: Callable[[], float] | None = None,
        sample_rate: int = 16000,
        chunk_samples: int = 1280,
        oww_threshold: float = 0.55,
        whisper_model: str = "base.en",
        input_device_name: str = "",
    ) -> None:
        self.on_wake = on_wake
        self.on_barge_in = on_barge_in
        self.is_tts_speaking = is_tts_speaking or (lambda: False)
        self.tts_started_at = tts_started_at or (lambda: 0.0)
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self.oww_threshold = oww_threshold
        self.whisper_model = (whisper_model or "base.en").strip() or "base.en"
        self.input_device_name = (input_device_name or "").strip()

        self.enabled: bool = False
        self._target_enabled: bool = False
        self._paused: bool = False
        self._stop_event = threading.Event()
        self._stream_lock = threading.RLock()
        self._stream: Any = None
        self._rx_queue: queue.SimpleQueue[tuple[np.ndarray, float] | None] | None = None
        self._passthrough_cb: Callable[[np.ndarray], None] | None = None
        self._oww: Any = None
        self._whisper: Any = None
        self._whisper_lock = threading.Lock()
        self._ring: deque[np.ndarray] = deque(maxlen=24)  # ~1.92s rolling buffer at 80ms/chunk
        self._ambient_rms: float = 160.0
        self._calib_frames: int = 0
        self._speech_frames: int = 0
        self._silence_hangover: int = 0
        self._barge_frames: int = 0
        self._barge_buf: list[np.ndarray] = []
        self._last_spot_ts: float = 0.0
        self._last_wake_ts: float = 0.0
        self._spot_busy: bool = False
        self.last_transcript: str = ""
        self.last_error: str = ""

    def _init_openwakeword(self) -> None:
        if self._oww is not None:
            return
        try:
            from openwakeword.model import Model

            models: list[str] = ["hey_jarvis"]
            if CUSTOM_WAKE_DIR.is_dir():
                for p in CUSTOM_WAKE_DIR.glob("*.onnx"):
                    models.append(str(p))
            self._oww = Model(
                wakeword_models=models,
                vad_threshold=0.48,
                inference_framework="onnx",
            )
        except Exception as exc:
            self._oww = None
            self.last_error = f"openwakeword init: {exc}"

    def _get_tiny_whisper(self) -> Any:
        if self._whisper is not None:
            return self._whisper
        with self._whisper_lock:
            if self._whisper is None:
                from faster_whisper import WhisperModel

                for candidate in (self.whisper_model, "tiny.en"):
                    for local_only in (True, False):
                        try:
                            self._whisper = WhisperModel(
                                candidate,
                                device="cpu",
                                compute_type="int8",
                                local_files_only=local_only,
                            )
                            return self._whisper
                        except Exception:
                            continue
                raise RuntimeError(f"Unable to load Whisper wake model: {self.whisper_model}")
        return self._whisper

    def _check_hey_peter_async(self, snapshot: list[np.ndarray]) -> None:
        if self._spot_busy or not self.enabled or self._paused:
            return
        self._spot_busy = True

        def _worker() -> None:
            try:
                if not self.enabled or self._paused:
                    return
                audio = np.concatenate(snapshot, axis=0)
                if audio.size < int(self.sample_rate * 0.45):
                    return
                from backend.voice import enhance_wav_for_stt

                raw_wav = _pcm_to_wav_bytes(audio, self.sample_rate)
                wav_bytes = enhance_wav_for_stt(raw_wav, target_rms=3600.0, max_gain=6.0)
                model = self._get_tiny_whisper()
                # No wake-word initial_prompt so idle hum cannot hallucinate "Hey Peter"
                segments, _ = model.transcribe(
                    io.BytesIO(wav_bytes),
                    beam_size=1,
                    vad_filter=True,
                    condition_on_previous_text=False,
                    no_speech_threshold=0.62,
                    log_prob_threshold=-1.35,
                )
                valid_parts: list[str] = []
                for seg in segments:
                    no_sp = getattr(seg, "no_speech_prob", 0.0)
                    avg_lp = getattr(seg, "avg_logprob", 0.0)
                    if no_sp <= 0.65 and avg_lp >= -1.45 and seg.text.strip():
                        valid_parts.append(seg.text.strip())
                text = " ".join(valid_parts)
                if text:
                    self.last_transcript = text
                matched = matches_wake_phrase(text)
                if matched and self.enabled and not self._paused and (time.monotonic() - self._last_wake_ts) >= 2.2:
                    self._last_wake_ts = time.monotonic()
                    self._ring.clear()
                    self.on_wake(matched)
            except Exception:
                pass
            finally:
                self._spot_busy = False

        threading.Thread(target=_worker, name="wake-phrase-spotter", daemon=True).start()

    def _process_chunk(self, mono_int16: np.ndarray, now: float) -> None:
        if self._paused or not self.enabled:
            return

        rms = float(np.sqrt(np.mean(mono_int16.astype(np.float32) ** 2))) if mono_int16.size else 0.0
        self._ring.append(mono_int16.copy())

        speaking_now = self.is_tts_speaking()

        # 1. openwakeword ONNX streaming detection (works during idle AND TTS barge-in)
        if self._oww is not None and mono_int16.size == self.chunk_samples:
            try:
                preds = self._oww.predict(mono_int16)
                for name, score in preds.items():
                    if float(score) >= self.oww_threshold and (now - self._last_wake_ts) >= 2.2:
                        self._last_wake_ts = now
                        self._oww.reset()
                        if speaking_now and self.on_barge_in is not None:
                            self.on_barge_in([mono_int16.copy()])
                        else:
                            self.on_wake(str(name))
                        return
            except Exception:
                pass

        # 2. Voice Barge-In while Neural TTS is actively playing
        if speaking_now:
            # 380ms echo grace period after TTS starts, plus elevated voice threshold above speaker echo
            if now - self.tts_started_at() < 0.38:
                return
            barge_thresh = max(850.0, self._ambient_rms * 3.0)
            vad_ok = True
            if rms >= barge_thresh and self._oww is not None and getattr(self._oww, "vad", None) is not None and mono_int16.size == self.chunk_samples:
                try:
                    vad_ok = float(self._oww.vad.predict(mono_int16)) >= 0.55
                except Exception:
                    vad_ok = True
            if rms >= barge_thresh and vad_ok:
                self._barge_frames += 1
                self._barge_buf.append(mono_int16.copy())
                if self._barge_frames >= 3 and self.on_barge_in is not None:
                    seed = list(self._barge_buf)
                    self._barge_frames = 0
                    self._barge_buf.clear()
                    self._last_wake_ts = now
                    self.on_barge_in(seed)
            else:
                self._barge_frames = 0
                self._barge_buf.clear()
            return

        self._barge_frames = 0
        self._barge_buf.clear()

        # 3. Calibrate real room/mic noise floor cleanly (supports quiet Bluetooth & noisier laptop mics)
        if self._calib_frames < 8:
            self._calib_frames += 1
            sample_rms = max(40.0, min(950.0, rms))
            if self._calib_frames == 1:
                self._ambient_rms = sample_rms
            else:
                self._ambient_rms = 0.72 * self._ambient_rms + 0.28 * sample_rms
            return

        # Slowly adapt ambient baseline downward on quiet frames, capped at 950 so normal speech still wakes
        if rms <= max(750.0, self._ambient_rms * 1.5):
            alpha = 0.14 if rms < self._ambient_rms else 0.04
            self._ambient_rms = max(40.0, min(950.0, (1.0 - alpha) * self._ambient_rms + alpha * rms))

        # Check Silero VAD first when available; require both acoustic speech presence & RMS over ambient
        vad_score: float | None = None
        if self._oww is not None and getattr(self._oww, "vad", None) is not None and mono_int16.size == self.chunk_samples:
            try:
                vad_score = float(self._oww.vad.predict(mono_int16))
            except Exception:
                vad_score = None

        if vad_score is not None:
            # Trust Silero neural VAD when clearly human speech, while filtering low-level mic hum
            is_speech = (vad_score >= 0.45 and rms >= max(160.0, self._ambient_rms * 1.35)) or (
                vad_score >= 0.28 and rms >= max(260.0, self._ambient_rms * 1.5)
            )
        else:
            is_speech = rms >= max(300.0, self._ambient_rms * 1.65)

        if is_speech:
            self._speech_frames += 1
            self._silence_hangover = 2
            if self._speech_frames in (5, 9) and (now - self._last_spot_ts) >= 0.95 and (now - self._last_wake_ts) >= 2.2:
                self._last_spot_ts = now
                self._check_hey_peter_async(list(self._ring))
        else:
            if self._silence_hangover > 0 and self._speech_frames > 0:
                self._silence_hangover -= 1
                return
            if 2 <= self._speech_frames < 9 and (now - self._last_spot_ts) >= 0.75 and (now - self._last_wake_ts) >= 2.2:
                self._last_spot_ts = now
                self._check_hey_peter_async(list(self._ring))
            self._speech_frames = 0
            self._silence_hangover = 0

    def is_streaming_active(self) -> bool:
        with self._stream_lock:
            return self.enabled and self._stream is not None and not self._stop_event.is_set()

    def start_passthrough(self, cb: Callable[[np.ndarray], None]) -> bool:
        """Route live 16 kHz chunks straight to command capture without closing Bluetooth HFP."""
        with self._stream_lock:
            if not self.is_streaming_active():
                return False
            self._passthrough_cb = cb
            self._speech_frames = 0
            self._silence_hangover = 0
            self._barge_frames = 0
            self._barge_buf.clear()
            return True

    def stop_passthrough(self) -> None:
        with self._stream_lock:
            self._passthrough_cb = None
            self._speech_frames = 0
            self._silence_hangover = 0
            self._barge_frames = 0
            self._calib_frames = 0
            self._ring.clear()

    def _close_stream_locked(self) -> None:
        self._passthrough_cb = None
        rx_q = self._rx_queue
        self._rx_queue = None
        if rx_q is not None:
            try:
                rx_q.put_nowait(None)
            except Exception:
                pass
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def start(self) -> bool:
        with self._stream_lock:
            self._target_enabled = True
            self._stop_event.clear()
            if self._stream is not None and self.enabled:
                return True

        self._init_openwakeword()

        with self._stream_lock:
            # If user toggled OFF or stopped while ONNX was initializing, never open mic stream!
            if not self._target_enabled or self._stop_event.is_set() or self._paused:
                self.enabled = False
                return False

            self._calib_frames = 0
            self._speech_frames = 0
            self._silence_hangover = 0
            self._close_stream_locked()
            try:
                import sounddevice as sd

                dev_idx, dev_rate = select_preferred_input_device(self.input_device_name)
                rx_q: queue.SimpleQueue[tuple[np.ndarray, float] | None] = queue.SimpleQueue()
                self._rx_queue = rx_q

                def _audio_worker() -> None:
                    accum = np.zeros((0,), dtype=np.int16)
                    while True:
                        item = rx_q.get()
                        if item is None:
                            break
                        mono_raw, ts = item
                        mono16 = resample_mono_to_16k(mono_raw, dev_rate)
                        if mono16.size == 0:
                            continue

                        pt_cb = self._passthrough_cb
                        if pt_cb is not None:
                            accum = np.zeros((0,), dtype=np.int16)
                            try:
                                pt_cb(mono16)
                            except Exception:
                                pass
                            continue

                        accum = np.concatenate([accum, mono16]) if accum.size else mono16
                        while accum.size >= self.chunk_samples:
                            chunk = accum[: self.chunk_samples]
                            accum = accum[self.chunk_samples :]
                            try:
                                self._process_chunk(chunk, ts)
                            except Exception:
                                pass

                threading.Thread(target=_audio_worker, name="wake-audio-loop", daemon=True).start()

                def _cb(indata, _frames, _time_info, _status) -> None:
                    # Strictly non-blocking enqueue; never run ONNX or close streams inside PortAudio C thread
                    try:
                        mono = (indata[:, 0] if indata.ndim > 1 else indata).copy()
                        rx_q.put_nowait((mono, time.monotonic()))
                    except Exception:
                        pass

                stream_kwargs: dict[str, Any] = {
                    "samplerate": dev_rate,
                    "channels": 1,
                    "dtype": "int16",
                    "blocksize": 0,
                    "callback": _cb,
                }
                if dev_idx is not None:
                    stream_kwargs["device"] = dev_idx

                self._stream = sd.InputStream(**stream_kwargs)
                self._stream.start()
                self.enabled = True
                self.last_error = ""
            except Exception as exc:
                self._close_stream_locked()
                self.last_error = str(exc)
                self.enabled = False
                self._target_enabled = False
                return False

        # Pre-warm tiny.en AFTER InputStream is open so ctranslate2 import never stalls mic callbacks
        def _prewarm() -> None:
            time.sleep(0.25)
            if self.enabled and not self._stop_event.is_set():
                try:
                    self._get_tiny_whisper()
                except Exception:
                    pass

        threading.Thread(target=_prewarm, name="wake-whisper-warm", daemon=True).start()
        return True

    def pause_for_capture(self) -> None:
        """Pause and release mic cleanly before active command capture starts."""
        with self._stream_lock:
            self._paused = True
            self._close_stream_locked()

    def resume_after_capture(self) -> None:
        """Re-open passive wake-word / barge-in mic stream after command capture finishes."""
        with self._stream_lock:
            self._paused = False
            self._speech_frames = 0
            self._silence_hangover = 0
            self._barge_frames = 0
            self._calib_frames = 0
            self._ring.clear()
            should_resume = self._target_enabled and not self._stop_event.is_set() and self._stream is None
        if should_resume:
            self.start()

    def stop(self) -> None:
        with self._stream_lock:
            self._target_enabled = False
            self.enabled = False
            self._paused = False
            self._stop_event.set()
            self._speech_frames = 0
            self._silence_hangover = 0
            self._barge_frames = 0
            self._ring.clear()
            self._close_stream_locked()
