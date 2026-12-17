"""Follow a local WAV in real time and publish sample position plus features.

The thread sleeps between chunks. It never renders LEDs. ``publish`` is called
with the position in seconds after each chunk so the external clock can be
corrected from samples instead of from a free-running guess.
"""

from __future__ import annotations

import math
import struct
import subprocess
import threading
import time
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from music.source import ffmpeg_pcm_command
from music.tempo import TempoTracker

Publish = Callable[[float, dict[str, Any] | None, float, str], None]


class FollowControl:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seek: float | None = None
        self._stop = threading.Event()

    def stopped(self) -> bool:
        return self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()

    def wait(self, seconds: float) -> None:
        if seconds > 0:
            self._stop.wait(seconds)

    def request_seek(self, position: float) -> None:
        with self._lock:
            self._seek = float(position)

    def take_seek(self) -> float | None:
        with self._lock:
            value = self._seek
            self._seek = None
            return value


def features_from_pcm(raw: bytes) -> dict[str, Any]:
    """RMS, onset hint, silence, and a speech-like zero-crossing flag.

    Speech is a heuristic for ambient fallback, not a transcription.
    """
    if len(raw) < 4:
        return {"rms": 0.0, "onset": 0.0, "bpm": None, "speech": False, "silence": True}
    count = len(raw) // 2
    samples = struct.unpack("<" + "h" * count, raw[: count * 2])
    total = 0.0
    crossings = 0
    previous = 0
    for sample in samples:
        unit = sample / 32768.0
        total += unit * unit
        if (sample >= 0) != (previous >= 0):
            crossings += 1
        previous = sample
    rms = math.sqrt(total / len(samples))
    zcr = crossings / len(samples)
    return {
        "rms": round(rms, 4),
        "onset": 0.0,
        "bpm": None,
        "speech": rms >= 0.02 and zcr >= 0.18,
        "silence": rms < 0.008,
    }


def pcm_rms(raw: bytes, channels: int, width: int) -> float:
    if width != 2 or not raw:
        return 0.0
    count = len(raw) // 2
    if count <= 0:
        return 0.0
    samples = struct.unpack("<" + "h" * count, raw[: count * 2])
    if channels > 1:
        samples = samples[::channels]
    if not samples:
        return 0.0
    total = 0.0
    for sample in samples:
        unit = sample / 32768.0
        total += unit * unit
    return math.sqrt(total / len(samples))


def read_chunk(handle: wave.Wave_read, frames: int) -> tuple[bytes, float]:
    """Read up to ``frames`` and return PCM plus the position after the read."""
    raw = handle.readframes(frames)
    rate = handle.getframerate() or 1
    return raw, handle.tell() / rate


def follow_wav(
    path: str | Path,
    control: FollowControl,
    publish: Publish,
    *,
    chunk_seconds: float = 0.25,
) -> None:
    try:
        handle = wave.open(str(path), "rb")
    except (wave.Error, OSError, FileNotFoundError) as exc:
        publish(0.0, None, 0.0, str(exc))
        return
    with handle:
        rate = handle.getframerate() or 22050
        channels = handle.getnchannels() or 1
        width = handle.getsampwidth() or 2
        chunk = max(1, int(rate * chunk_seconds))
        previous = 0.0
        while not control.stopped():
            seek = control.take_seek()
            if seek is not None:
                frame = max(0, min(max(0, handle.getnframes() - 1), int(seek * rate)))
                handle.setpos(frame)
            started = time.perf_counter()
            raw, position = read_chunk(handle, chunk)
            if not raw:
                publish(
                    position,
                    {"rms": 0.0, "onset": 0.0, "bpm": None, "speech": False, "silence": True},
                    0.4,
                    "",
                )
                return
            level = pcm_rms(raw, channels, width)
            onset = 1.0 if level > max(0.05, previous * 1.7) else 0.0
            previous = level
            publish(
                position,
                {
                    "rms": round(level, 4),
                    "onset": onset,
                    "bpm": None,
                    "speech": False,
                    "silence": level < 0.008,
                },
                0.9,
                "",
            )
            control.wait(chunk_seconds - (time.perf_counter() - started))


def follow_pcm(
    read: Callable[[int], bytes],
    control: FollowControl,
    publish: Publish,
    *,
    sample_rate: int = 22050,
    chunk_seconds: float = 0.25,
    close: Callable[[], None] | None = None,
) -> None:
    """Read mono s16le chunks and publish features. Position is stream time.

    A live stream is not a recording clock. Confidence stays low so the
    director stays in reactive or ambient mode until something else aligns it.
    """
    chunk = max(2, int(sample_rate * chunk_seconds) * 2)
    position = 0.0
    previous = 0.0
    tempo = TempoTracker()
    try:
        while not control.stopped():
            started = time.perf_counter()
            try:
                raw = read(chunk)
            except OSError as exc:
                publish(position, None, 0.0, str(exc))
                return
            if not raw:
                publish(
                    position,
                    {"rms": 0.0, "onset": 0.0, "bpm": None, "speech": False, "silence": True},
                    0.2,
                    "stream ended",
                )
                return
            features = features_from_pcm(raw)
            level = float(features["rms"])
            features["onset"] = 1.0 if level > max(0.05, previous * 1.7) else 0.0
            tempo.push(raw, position, sample_rate)
            if tempo.phase:
                features["beat_age"] = tempo.phase[2]
            if tempo.bpm is not None and tempo.confidence >= 0.45:
                features["bpm"] = tempo.bpm
                features["bpm_confidence"] = tempo.confidence
            previous = level
            position += len(raw) / 2 / sample_rate
            publish(position, features, 0.25, "")
            control.wait(chunk_seconds - (time.perf_counter() - started))
    finally:
        if close is not None:
            close()


class Follower:
    """One WAV follower. Starting another replaces it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._control: FollowControl | None = None
        self._thread: threading.Thread | None = None

    def start_wav(self, path: str | Path, publish: Publish, *, seek: float | None = None) -> None:
        self.stop()
        control = FollowControl()
        if seek:
            control.request_seek(seek)
        thread = threading.Thread(
            target=follow_wav,
            args=(path, control, publish),
            name="music-follow",
            daemon=True,
        )
        with self._lock:
            self._control = control
            self._thread = thread
        thread.start()

    def start_stream(self, source: str, publish: Publish, *, sample_rate: int = 22050) -> None:
        """Decode ``source`` with ffmpeg on a background thread."""
        self.stop()
        command = ffmpeg_pcm_command(source, sample_rate)
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        assert process.stdout is not None

        def close() -> None:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.kill()

        control = FollowControl()
        thread = threading.Thread(
            target=follow_pcm,
            kwargs={
                "read": process.stdout.read,
                "control": control,
                "publish": publish,
                "sample_rate": sample_rate,
                "close": close,
            },
            name="music-stream",
            daemon=True,
        )
        with self._lock:
            self._control = control
            self._thread = thread
        thread.start()

    def seek(self, position: float) -> None:
        with self._lock:
            control = self._control
        if control is not None and not control.stopped():
            control.request_seek(position)

    def stop(self) -> None:
        with self._lock:
            control = self._control
            thread = self._thread
            self._control = None
            self._thread = None
        if control is not None:
            control.stop()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def running(self) -> bool:
        with self._lock:
            thread = self._thread
        return thread is not None and thread.is_alive()


FOLLOWER = Follower()
