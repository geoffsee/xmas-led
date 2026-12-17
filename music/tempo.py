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


def pulse_onsets(raw: bytes, origin: float, sample_rate: int = 22050) -> list[float]:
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
    previous = 0.0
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
        self.bpm: float | None = None
        self.confidence = 0.0

    def push(self, raw: bytes, origin: float, sample_rate: int = 22050) -> None:
        for hit in pulse_onsets(raw, origin, sample_rate):
            if not self._onsets or hit - self._onsets[-1] >= 0.18:
                self._onsets.append(hit)
        if origin > 12:
            self._onsets = [hit for hit in self._onsets if origin - hit <= 12]
        bpm, confidence = estimate_bpm(self._onsets)
        self.confidence = confidence
        if bpm is None:
            return
        if self.bpm is None:
            self.bpm = bpm
        else:
            self.bpm = round(self.bpm * 0.65 + bpm * 0.35, 1)
