from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
import io
import re
import socket
import threading
import time
from typing import Any, Callable

import numpy as np

DEFAULT_EDGE_VOICE = "en-US-AndrewNeural"
VOICE_PRESETS: list[dict[str, str]] = [
    {"id": "en-US-AndrewNeural", "label": "Andrew — Natural Male (US)", "style": "Natural Assistant"},
    {"id": "en-GB-OliverNeural", "label": "Oliver — British Male (UK)", "style": "Jarvis / Butler"},
    {"id": "en-US-ChristopherNeural", "label": "Christopher — Deep Male (US)", "style": "Deep Narrator"},
    {"id": "en-US-GuyNeural", "label": "Guy — Casual Male (US)", "style": "Friendly Hero"},
    {"id": "en-US-BrianNeural", "label": "Brian — Crisp Male (US)", "style": "Studio Clear"},
    {"id": "en-US-AriaNeural", "label": "Aria — Expressive Female (US)", "style": "Dynamic"},
    {"id": "en-GB-HollieNeural", "label": "Hollie — British Female (UK)", "style": "Warm UK"},
    {"id": "en-AU-WilliamMultilingualNeural", "label": "William — Australian Male", "style": "Relaxed"},
    {"id": "en-IN-PrabhatNeural", "label": "Prabhat — Indian Male (IN)", "style": "Natural IN"},
    {"id": "en-IN-NeerjaNeural", "label": "Neerja — Indian Female (IN)", "style": "Warm IN"},
]
_PCM_CACHE_MAX = 16
_PCM_CACHE: OrderedDict[tuple[str, int, int, str], np.ndarray] = OrderedDict()
_CACHE_LOCK = threading.Lock()


def clean_text_for_speech(text: str) -> str:
    """Strip URLs, markdown artifacts, and long hashes so spoken replies sound natural."""
    cleaned = re.sub(r"https?://\S+", "that link", text or "")
    cleaned = re.sub(r"\*{1,2}|__|`|#{1,6}\s*", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:1200]


def _cache_get(key: tuple[str, int, int, str]) -> np.ndarray | None:
    with _CACHE_LOCK:
        val = _PCM_CACHE.get(key)
        if val is not None:
            _PCM_CACHE.move_to_end(key)
        return val


def _cache_put(key: tuple[str, int, int, str], pcm: np.ndarray) -> None:
    if pcm.size == 0 or pcm.nbytes > 8 * 1024 * 1024:
        return
    with _CACHE_LOCK:
        _PCM_CACHE[key] = pcm
        _PCM_CACHE.move_to_end(key)
        while len(_PCM_CACHE) > _PCM_CACHE_MAX:
            _PCM_CACHE.popitem(last=False)


def synthesize_edge_mp3(text: str, voice: str = DEFAULT_EDGE_VOICE) -> bytes:
    """Synthesize natural neural speech to MP3 bytes via Microsoft Edge TTS."""
    import aiohttp
    import edge_tts

    clean = clean_text_for_speech(text)
    if not clean:
        return b""

    async def _run() -> bytes:
        conn = aiohttp.TCPConnector(family=socket.AF_INET)
        try:
            comm = edge_tts.Communicate(clean, voice, connector=conn)
            buf = io.BytesIO()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    buf.write(chunk["data"])
            return buf.getvalue()
        finally:
            await conn.close()
            await asyncio.sleep(0.08)

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(_run())
    finally:
        loop.close()


def decode_mp3_to_pcm16(
    mp3_bytes: bytes,
    sample_rate: int = 24000,
    channels: int = 1,
) -> np.ndarray:
    """Decode MP3 bytes into int16 PCM samples using PyAV (zero stride-padding garbage)."""
    import av

    if not mp3_bytes:
        return np.zeros((0,), dtype=np.int16)

    target_channels = 2 if channels >= 2 else 1
    layout = "stereo" if target_channels == 2 else "mono"
    buf = io.BytesIO(mp3_bytes)
    container = av.open(buf, format="mp3")
    resampler = av.AudioResampler(format="s16", layout=layout, rate=sample_rate)
    arrays: list[np.ndarray] = []
    try:
        for frame in container.decode(audio=0):
            for out_frame in resampler.resample(frame):
                arr = out_frame.to_ndarray()
                arrays.append(arr.reshape(-1, target_channels) if target_channels > 1 else arr.reshape(-1))
        for out_frame in resampler.resample(None):
            arr = out_frame.to_ndarray()
            arrays.append(arr.reshape(-1, target_channels) if target_channels > 1 else arr.reshape(-1))
    finally:
        container.close()

    if not arrays:
        return np.zeros((0, target_channels), dtype=np.int16) if target_channels > 1 else np.zeros((0,), dtype=np.int16)
    return np.concatenate(arrays, axis=0)


def _get_output_device_format() -> tuple[int, int]:
    """Query default Windows output device native rate/channels so Bluetooth/MME never buzzes."""
    try:
        import sounddevice as sd

        info = sd.query_devices(kind="output")
        rate = int(round(float(info.get("default_samplerate") or 44100)))
        if rate < 16000 or rate > 96000:
            rate = 44100
        ch = 2 if int(info.get("max_output_channels") or 2) >= 2 else 1
        return rate, ch
    except Exception:
        return 44100, 2


class NeuralSpeaker:
    """Interruptible streaming Neural TTS player (Edge TTS + PyAV + callback sounddevice)."""

    def __init__(
        self,
        voice: str = DEFAULT_EDGE_VOICE,
        on_state_change: Callable[[bool, str | None], None] | None = None,
    ) -> None:
        self.voice = voice
        self.on_state_change = on_state_change
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._gen: int = 0
        self.is_speaking: bool = False
        self.current_msg_id: str | None = None
        self.started_at: float = 0.0

    def _emit_state(self, speaking: bool, msg_id: str | None) -> None:
        self.is_speaking = speaking
        self.current_msg_id = msg_id if speaking else None
        if self.on_state_change is not None:
            try:
                self.on_state_change(speaking, self.current_msg_id)
            except Exception:
                pass

    def stop(self) -> None:
        """Stop current speech immediately (<40ms for barge-in)."""
        with self._lock:
            self._gen += 1
            self._stop_event.set()
        if self.is_speaking:
            self._emit_state(False, None)

    def _play_pcm_queue(
        self,
        queue: deque[np.ndarray],
        queue_lock: threading.Lock,
        download_done: threading.Event,
        sample_rate: int,
        channels: int,
        gen: int,
    ) -> None:
        import sounddevice as sd

        done_event = threading.Event()
        partial_buf: list[np.ndarray] = []

        def _callback(outdata: np.ndarray, frames: int, _time_info: Any, _status: Any) -> None:
            if self._stop_event.is_set() or gen != self._gen:
                outdata.fill(0)
                done_event.set()
                raise sd.CallbackStop

            needed = frames
            written = 0
            while written < frames:
                if partial_buf:
                    head = partial_buf[0]
                    take = min(needed, int(head.shape[0]))
                    outdata[written : written + take] = head[:take]
                    if take == int(head.shape[0]):
                        partial_buf.pop(0)
                    else:
                        partial_buf[0] = head[take:]
                    written += take
                    needed -= take
                    continue

                with queue_lock:
                    nxt = queue.popleft() if queue else None
                if nxt is not None:
                    partial_buf.append(nxt)
                    continue

                # No queued audio right now
                outdata[written:].fill(0)
                if download_done.is_set():
                    done_event.set()
                    raise sd.CallbackStop
                break

        with sd.OutputStream(
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
            blocksize=1024,
            latency="high",
            callback=_callback,
        ):
            while not done_event.is_set():
                if self._stop_event.is_set() or gen != self._gen:
                    break
                done_event.wait(timeout=0.05)

    def _play_pcm_interruptible(
        self,
        pcm: np.ndarray,
        sample_rate: int,
        gen: int,
        channels: int | None = None,
    ) -> None:
        if pcm.size == 0 or self._stop_event.is_set() or gen != self._gen:
            return
        ch = channels if channels is not None else (pcm.shape[1] if pcm.ndim == 2 else 1)
        arr = pcm if pcm.ndim == 2 else pcm.reshape(-1, 1)
        queue: deque[np.ndarray] = deque([arr])
        done = threading.Event()
        done.set()
        self._play_pcm_queue(queue, threading.Lock(), done, sample_rate, ch, gen)

    def _speak_offline_fallback(self, clean: str, gen: int) -> None:
        if self._stop_event.is_set() or gen != self._gen:
            return
        try:
            import pythoncom

            pythoncom.CoInitialize()
        except Exception:
            pass
        try:
            import pyttsx3

            engine = pyttsx3.init()
            engine.setProperty("rate", 178)
            engine.say(clean)
            engine.runAndWait()
        except Exception:
            pass

    def speak_async(self, text: str, msg_id: str = "__tts__", voice: str | None = None) -> bool:
        clean = clean_text_for_speech(text)
        if not clean:
            return False

        with self._lock:
            self._gen += 1
            gen = self._gen
            self._stop_event.clear()
            self.started_at = time.monotonic()

        self._emit_state(True, msg_id)
        chosen_voice = (voice or self.voice).strip() or DEFAULT_EDGE_VOICE

        def _worker() -> None:
            try:
                sample_rate, channels = _get_output_device_format()
                cache_key = (chosen_voice, sample_rate, channels, clean)
                cached = _cache_get(cache_key)
                if cached is not None:
                    self._play_pcm_interruptible(cached, sample_rate, gen, channels=channels)
                    return

                ok = self._stream_edge_to_speaker(clean, chosen_voice, sample_rate, channels, gen, cache_key)
                if not ok and not self._stop_event.is_set() and gen == self._gen:
                    self._speak_offline_fallback(clean, gen)
            finally:
                with self._lock:
                    if gen == self._gen:
                        self._emit_state(False, None)

        threading.Thread(target=_worker, name="peter-pool-tts", daemon=True).start()
        return True

    def _stream_edge_to_speaker(
        self,
        clean: str,
        voice: str,
        sample_rate: int,
        channels: int,
        gen: int,
        cache_key: tuple[str, int, int, str],
    ) -> bool:
        """Stream Edge TTS MP3 chunks, decode progressively with zero stride padding, and play."""
        try:
            import aiohttp
            import av
            import edge_tts
        except Exception:
            return False

        layout = "stereo" if channels >= 2 else "mono"
        queue: deque[np.ndarray] = deque()
        queue_lock = threading.Lock()
        download_done = threading.Event()
        playback_started = False
        player_thread: threading.Thread | None = None
        all_chunks: list[np.ndarray] = []
        buffered_samples = 0
        # Pre-buffer ~90ms so Bluetooth output opens smoothly without initial stutter
        prebuffer_target = int(sample_rate * 0.09)

        def _maybe_start_player() -> None:
            nonlocal playback_started, player_thread
            if playback_started or not all_chunks:
                return
            playback_started = True
            player_thread = threading.Thread(
                target=self._play_pcm_queue,
                args=(queue, queue_lock, download_done, sample_rate, channels, gen),
                name="peter-pool-audio-out",
                daemon=True,
            )
            player_thread.start()

        def _push_pcm(arr: np.ndarray) -> None:
            nonlocal buffered_samples
            if arr.size == 0:
                return
            shaped = arr.reshape(-1, channels)
            all_chunks.append(shaped)
            with queue_lock:
                queue.append(shaped)
            buffered_samples += int(shaped.shape[0])
            if buffered_samples >= prebuffer_target:
                _maybe_start_player()

        async def _run() -> bool:
            parser = av.CodecContext.create("mp3", "r")
            resampler = av.AudioResampler(format="s16", layout=layout, rate=sample_rate)
            conn = aiohttp.TCPConnector(family=socket.AF_INET)
            got_audio = False
            try:
                comm = edge_tts.Communicate(clean, voice, connector=conn)
                async for msg in comm.stream():
                    if self._stop_event.is_set() or gen != self._gen:
                        return True
                    if msg.get("type") == "audio" and msg.get("data"):
                        got_audio = True
                        for pkt in parser.parse(msg["data"]):
                            for frame in parser.decode(pkt):
                                for out_f in resampler.resample(frame):
                                    _push_pcm(out_f.to_ndarray())
                # Flush MP3 parser and audio resampler tail
                for pkt in parser.parse(b""):
                    for frame in parser.decode(pkt):
                        for out_f in resampler.resample(frame):
                            _push_pcm(out_f.to_ndarray())
                for out_f in resampler.resample(None):
                    _push_pcm(out_f.to_ndarray())
                return got_audio
            finally:
                await conn.close()
                await asyncio.sleep(0.08)

        loop = asyncio.new_event_loop()
        try:
            ok = loop.run_until_complete(_run())
        except Exception:
            ok = False
        finally:
            loop.close()

        download_done.set()
        if ok and all_chunks and not self._stop_event.is_set() and gen == self._gen:
            _maybe_start_player()
            try:
                _cache_put(cache_key, np.concatenate(all_chunks, axis=0))
            except Exception:
                pass
        if player_thread is not None:
            player_thread.join()
        return ok and bool(all_chunks)
