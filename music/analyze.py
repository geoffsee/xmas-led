"""Lightweight WAV analysis for the offline slice.

This is the fallback when Essentia and madmom are not installed. It reads
16-bit PCM with the stdlib ``wave`` module, finds click-like onsets, estimates
a tempo, and labels louder stretches as choruses. It does not transcribe
chords, drums, or lyrics. Those stay empty and the document is marked partial
when no chorus or verse contrast is found.
"""

from __future__ import annotations

import itertools
import math
import struct
import wave
from pathlib import Path

from music.contract import normalize_analysis, recording_id


def _rms(samples: list[float]) -> float:
    if not samples:
        return 0.0
    total = 0.0
    for sample in samples:
        total += sample * sample
    return math.sqrt(total / len(samples))


def _load_mono(path: Path) -> tuple[list[float], int]:
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        count = handle.getnframes()
        raw = handle.readframes(count)
    if width != 2 or rate <= 0:
        raise ValueError(f"{path} must be 16-bit PCM")
    usable = len(raw) // 2
    unpacked = struct.unpack("<" + "h" * usable, raw[: usable * 2])
    if channels > 1:
        mono = [
            unpacked[index] / 32768.0
            for index in range(0, len(unpacked), channels)
        ]
    else:
        mono = [sample / 32768.0 for sample in unpacked]
    return mono, rate


def analyze_wav(path: str | Path, *, title: str = "", artist: str = "") -> dict:
    """Return a version 1 analysis for a local WAV file."""
    audio_path = Path(path)
    samples, rate = _load_mono(audio_path)
    duration = len(samples) / rate if rate else 0.0
    window = max(1, int(rate * 0.02))
    hop = window
    envelopes: list[tuple[float, float]] = []
    for start in range(0, max(1, len(samples) - window), hop):
        envelopes.append((start / rate, _rms(samples[start : start + window])))
    if not envelopes:
        return normalize_analysis(
            {
                "partial": True,
                "recording": {
                    "title": title or audio_path.stem,
                    "artist": artist,
                    "duration": duration,
                    "source": str(audio_path),
                },
                "sources": ["wav-onsets"],
            }
        )
    floor = sorted(level for _time, level in envelopes)[len(envelopes) // 2]
    threshold = max(0.02, floor * 2.5)
    onsets: list[float] = []
    previous = 0.0
    for when, level in envelopes:
        if (
            level >= threshold
            and level > previous * 1.45
            and (not onsets or when - onsets[-1] >= 0.12)
        ):
            onsets.append(round(when, 4))
        previous = level
    intervals = [
        later - earlier
        for earlier, later in itertools.pairwise(onsets)
        if 0.2 <= later - earlier <= 2.0
    ]
    bpm = None
    tempo_confidence = 0.0
    if intervals:
        median = sorted(intervals)[len(intervals) // 2]
        if median > 0:
            bpm = round(60.0 / median, 3)
            tempo_confidence = 0.75
    downbeats = onsets[::4]
    beats_per_bar = 4
    # One-second energy for section labels.
    section_hop = max(1, rate)
    levels: list[tuple[float, float]] = []
    for start in range(0, len(samples), section_hop):
        chunk = samples[start : start + section_hop]
        levels.append((start / rate, _rms(chunk)))
    positive = sorted(level for _time, level in levels if level > 0)
    midpoint = positive[len(positive) // 2] if positive else 0.0
    chorus_line = midpoint * 1.35 if midpoint else 0.0
    sections: list[dict] = []
    for when, level in levels:
        role = "chorus" if chorus_line and level >= chorus_line else "verse"
        label = "Chorus" if role == "chorus" else "Verse"
        end = min(duration, when + 1.0)
        if sections and sections[-1]["role"] == role and abs(sections[-1]["end"] - when) < 0.05:
            sections[-1]["end"] = round(end, 4)
            sections[-1]["energy"] = round(max(sections[-1]["energy"], level), 4)
        else:
            sections.append(
                {
                    "start": round(when, 4),
                    "end": round(end, 4),
                    "label": label,
                    "role": role,
                    "energy": round(level, 4),
                }
            )
    overall_rms = _rms(samples)
    partial = not any(section["role"] == "chorus" for section in sections)
    identity_beats = onsets[:64]
    return normalize_analysis(
        {
            "partial": partial,
            "confidence": tempo_confidence,
            "recording": {
                "id": recording_id(title=title or audio_path.stem, bpm=bpm, beats=identity_beats),
                "title": title or audio_path.stem,
                "artist": artist,
                "duration": round(duration, 4),
                "source": str(audio_path),
            },
            "tempo": {"bpm": bpm, "confidence": tempo_confidence},
            "meter": {"beats_per_bar": beats_per_bar, "confidence": 0.4 if downbeats else 0.0},
            "beats": onsets,
            "downbeats": downbeats,
            "sections": sections,
            "loudness": {"rms": round(overall_rms, 4)},
            "sources": ["wav-onsets"],
        }
    )
