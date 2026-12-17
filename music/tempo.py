"""Tempo heard from the live stream.

The MIDI file still supplies the chart. This estimate is the pulse in the
audio: effect speed can follow it, and the page can show it. A few seconds of
onsets are required before a number is published.
"""

from __future__ import annotations

import itertools
import math
import struct


def pulse_ratio(chart_bpm: float | None, heard_bpm: float | None) -> float:
    """How much to scale a clip so its motion matches the heard pulse.

    Octaves fold back into range. A missing estimate leaves the clip alone.
    """
    try:
        chart = float(chart_bpm) if chart_bpm is not None else 0.0
        heard = float(heard_bpm) if heard_bpm is not None else 0.0
    except (TypeError, ValueError):
        return 1.0
    if chart <= 0 or heard <= 0:
        return 1.0
    ratio = heard / chart
    while ratio < 0.67:
        ratio *= 2.0
    while ratio > 1.5:
        ratio /= 2.0
    return min(1.35, max(0.75, ratio))


def pulse_onsets(
    raw: bytes, origin: float, sample_rate: int = 22050, previous: float = 0.0
) -> list[float]:
    """Times of energy peaks in one mono s16le chunk."""
    if sample_rate <= 0 or len(raw) < 4:
        return []
    count = len(raw) // 2
    samples = struct.unpack("<" + "h" * count, raw[: count * 2])
    hop = max(1, int(sample_rate * 0.02))
    energies: list[float] = []
    for start in range(0, count - hop + 1, hop):
        window = samples[start : start + hop]
        total = 0.0
        for sample in window:
            unit = sample / 32768.0
            total += unit * unit
        energies.append(math.sqrt(total / len(window)))
    found: list[float] = []
    for index, level in enumerate(energies):
        nxt = energies[index + 1] if index + 1 < len(energies) else 0.0
        if level >= 0.08 and level >= previous * 1.4 and level >= nxt:
            found.append(round(origin + index * 0.02, 4))
        previous = level
    return found


def estimate_bpm(onsets: list[float]) -> tuple[float | None, float]:
    """Mode of the recent gaps, folded into a dance tempo. Confidence is 0..1."""
    if len(onsets) < 6:
        return None, 0.0
    folded: list[float] = []
    for earlier, later in itertools.pairwise(onsets):
        gap = later - earlier
        if gap < 0.22 or gap > 2.2:
            continue
        bpm = 60.0 / gap
        while bpm > 180:
            bpm /= 2.0
        while bpm < 80:
            bpm *= 2.0
        folded.append(bpm)
    if len(folded) < 4:
        return None, 0.0
    bins: dict[int, int] = {}
    for bpm in folded:
        key = int(round(bpm / 2.0)) * 2
        bins[key] = bins.get(key, 0) + 1
    winner = max(bins, key=lambda key: bins[key])
    support = bins.get(winner - 2, 0) + bins[winner] + bins.get(winner + 2, 0)
    confidence = support / len(folded)
    if confidence < 0.45:
        return None, round(confidence, 3)
    return float(winner), round(confidence, 3)


class TempoTracker:
    """Onsets over the last 12 seconds, smoothed once a tempo is clear."""

    def __init__(self) -> None:
        self._onsets: list[float] = []
        self._previous = 0.0
        self.phase = None
        self.bpm: float | None = None
        self.confidence = 0.0

    def push(self, raw: bytes, origin: float, sample_rate: int = 22050) -> None:
        hits = pulse_onsets(raw, origin, sample_rate, self._previous)
        # Retain the boundary energy. Assuming silence introduces a fake
        # onset every 250 ms even on a completely steady input.
        tail = raw[-max(2, int(sample_rate * 0.02) * 2) :]
        samples = struct.unpack("<" + "h" * (len(tail) // 2), tail[: len(tail) // 2 * 2])
        self._previous = math.sqrt(sum(v * v for v in samples) / max(1, len(samples))) / 32768
        for hit in hits:
            if not self._onsets or hit - self._onsets[-1] >= 0.18:
                self._onsets.append(hit)
        if origin > 12:
            self._onsets = [hit for hit in self._onsets if origin - hit <= 12]
        self.phase = phase_estimate(self._onsets, origin + len(raw) / 2 / sample_rate)
        if self.phase:
            self.bpm, self.confidence, _ = self.phase
            return
        bpm, confidence = estimate_bpm(self._onsets)
        self.confidence = confidence
        if bpm is None:
            return
        if self.bpm is None:
            self.bpm = bpm
        else:
            self.bpm = round(self.bpm * 0.65 + bpm * 0.35, 1)


def phase_estimate(onsets, now):
    """Find a coherent grid across recent attacks, allowing missing beats."""
    if len(onsets) < 7 or now - onsets[-1] > 1.2 or onsets[-1] - onsets[0] < 3:
        return None
    best = None
    for bpm in range(78, 181):
        omega = math.tau * bpm / 60
        x = sum(math.cos(t * omega) for t in onsets)
        y = sum(math.sin(t * omega) for t in onsets)
        coherence = math.hypot(x, y) / len(onsets)
        if best is None or coherence > best[0]:
            best = (coherence, bpm, math.atan2(y, x) / omega)
    coherence, bpm, origin = best
    if coherence < 0.64:
        return None
    period = 60 / bpm
    return bpm, round(coherence, 3), (now - origin) % period


class BeatLock:
    """Slew the visual grid without modifying station time or the listener offset."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.shift = 0.0
        self.anchor = None
        self.period = None
        self.hits = 0
        self.updated = -100.0

    def observe(self, features, now):
        if features.get("speech") or features.get("silence") or features.get("beat_age") is None:
            self.hits = 0
            return
        period = 60 / features["bpm"]
        anchor = now - features["beat_age"]
        if (
            self.anchor is not None
            and abs(period - self.period) < 0.018
            and abs(math.remainder(anchor - self.anchor, period)) < 0.07
        ):
            self.hits += 1
        else:
            self.hits = 1
        self.anchor, self.period, self.updated = anchor, period, now

    def timing(self, now, playhead, bpm, offset):
        period = 60 / max(30, min(240, bpm or 100))
        locked = self.hits >= 3 and now - self.updated < 0.7
        target = 0.0
        if locked:
            age = now - self.anchor + offset
            if abs(period - self.period) < 0.025:
                target = max(-0.12, min(0.12, math.remainder(age - playhead, period)))
        self.shift += max(-0.001, min(0.001, target - self.shift))
        beat = age / self.period if locked else (playhead + self.shift) / period
        return (
            max(0.0, playhead + self.shift),
            (round((playhead - age) / self.period) + beat if locked else beat),
            locked,
        )
