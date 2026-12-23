"""Paint a matched score onto a frame the effect just drew.

The section clip keeps moving underneath. Melody is a short bright bead whose
height is the note. Bass warms the base. A kick lifts the lower part of the
cane and a snare cracks higher up. Both poles get the same music, with the
second pole a few pixels behind so the pair still reads as two canes.
"""

from __future__ import annotations

import math
from typing import Any

from effects.helpers import Rgb, lerp_rgb

MELODY: Rgb = (255, 244, 210)
BASS: Rgb = (170, 28, 22)
KICK: Rgb = (255, 248, 236)
SNARE: Rgb = (255, 255, 250)


def paint_notes(
    frame: list[Rgb],
    notes: list[dict[str, Any]],
    playhead: float,
    port_idx: int = 0,
    layers: dict | None = None,
) -> list[Rgb]:
    """Blend score notes that are ringing at ``playhead`` into ``frame``."""
    n = len(frame)
    if n == 0 or not notes:
        return frame
    echo = 3 if port_idx else 0
    window = 1.5 if layers and layers["trail"] else 0.4
    # Notes are sorted by time. Walk back from the first one after the playhead.
    hi = len(notes)
    lo = 0
    while lo < hi:
        mid = (lo + hi) // 2
        if float(notes[mid]["t"]) <= playhead:
            lo = mid + 1
        else:
            hi = mid
    index = lo - 1
    while index >= 0 and playhead - float(notes[index]["t"]) <= window:
        note = notes[index]
        index -= 1
        if note.get("port") not in (None, port_idx + 1):
            continue
        start = float(note["t"])
        age = playhead - start
        duration = float(note.get("d") or 0.0)
        if layers and layers["trail"] and note["kind"] == "melody":
            duration = max(duration, min(window, note.get("hold", 0)))
        if age < 0 or age >= duration:
            continue
        if note.get("kind") == "sweep":
            progress = age / duration
            direction = note.get("direction")
            reverse = direction == "fall" or (direction == "cross" and port_idx == 1)
            center = 1.0 - progress if reverse else progress
            _band(frame, (0.95 - 0.45 * progress), (145, 220, 255), center, 0.14)
            continue
        env = (1.0 - age / duration) ** 1.35
        gain = env * (0.4 + 0.6 * float(note.get("v") or 0.0))
        if gain < 0.04:
            continue
        kind = str(note.get("kind") or "")
        if layers:
            gain *= layers["drums" if kind in ("kick", "snare") else "melody"]
        if kind == "melody":
            _bead(
                frame,
                float(note.get("pos") or 0.0),
                gain,
                (255, 255, 255) if layers else MELODY,
                echo,
            )
        elif kind == "bass":
            _base(frame, gain * 0.85, (20, 168, 98) if layers else BASS, 0.24)
        elif kind == "kick":
            _base(frame, gain * 0.9, KICK, 0.4)
        elif kind == "snare":
            _band(frame, gain * 0.7, SNARE, 0.58, 0.28)
    return frame


def _bead(frame: list[Rgb], pos: float, gain: float, color: Rgb, echo: int) -> None:
    n = len(frame)
    center = pos * (n - 1) + echo
    for offset in range(-4, 5):
        pixel = int(round(center)) + offset
        if pixel < 0 or pixel >= n:
            continue
        weight = gain * math.exp(-(offset * offset) / 3.2)
        frame[pixel] = lerp_rgb(frame[pixel], color, min(0.92, weight))


def _base(frame: list[Rgb], gain: float, color: Rgb, fraction: float) -> None:
    n = len(frame)
    span = max(4, int(n * fraction))
    for pixel in range(min(n, span)):
        falloff = 1.0 - pixel / span
        frame[pixel] = lerp_rgb(frame[pixel], color, min(0.88, gain * falloff))


def _band(frame: list[Rgb], gain: float, color: Rgb, center: float, width: float) -> None:
    n = len(frame)
    for pixel in range(n):
        pos = pixel / max(1, n - 1)
        distance = abs(pos - center) / width
        if distance >= 1:
            continue
        falloff = 1.0 - distance
        frame[pixel] = lerp_rgb(frame[pixel], color, min(0.75, gain * falloff * falloff))
