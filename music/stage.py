"""Station-only lighting dynamics. Manual frames and blackout bypass all fades."""

import math

from effects.helpers import lerp_rgb, smoothstep

MOTIONS = ("relay", "mirror", "bells", "nose", "bounce", "march", "off")
LEVELS = {
    "intro": 0.15,
    "verse": 0.4,
    "chorus": 1.0,
    "break": 0.23,
    "outro": 0.52,
    "phrase": 0.62,
    "build": 0.55,
    "finale": 1.0,
}


def scene_at(sections, t, length):
    section = next((s for s in sections if s["start"] <= t < s["end"]), {})
    role = section.get("role", "phrase")
    start = section.get("start", 0)
    end = section.get("end", length)
    level = LEVELS.get(role, 0.55)
    if role == "build":
        level += 0.45 * (t - start) / max(0.01, end - start)
    if end < length and end - t < 2.5:
        upcoming = next((s for s in sections if s["start"] == end), {})
        if upcoming.get("role") in ("chorus", "finale"):
            level += (1 - level) * (1 - (end - t) / 2.5) ** 2
    level *= min(1.0, max(0.15, 0.15 + t * 0.25), max(0.0, (length - t) / 1.65))
    return (
        section.get("label", ""),
        level,
        section.get("motion", "mirror" if role == "chorus" else "off"),
    )


def accent(frame, motion, beat, idx):
    """Local moving highlights. The phase may follow either audio or the score."""
    phase = beat % 1
    side = int(beat) % 2
    if motion == "off":
        return
    tint = (210, 240, 255)
    if motion == "relay":
        if idx != side:
            return
        pos = phase if idx == 0 else 1 - phase
    elif motion == "nose":
        if idx != side:
            return
        pos = 0.28 + 0.67 * math.sin(math.pi * phase)
        tint = (255, 4, 1)
    elif motion == "mirror":
        pos = abs(phase - 0.5) * 1.85
        if idx:
            pos = 1 - pos
    elif motion == "bounce":
        pos = 0.05 + 0.9 * (1 - (2 * ((phase + idx * 0.5) % 1) - 1) ** 2)
    elif motion == "march":
        pos = 0.14 + 0.24 * ((int(beat) // 2) % 4)
        if side != idx:
            return
    elif motion == "bells":
        pos = 1 - ((phase + 0.35 * idx) % 1)
    else:
        return
    n = len(frame)
    center = round(pos * (n - 1))
    width = max(2, n // 10)
    gain = 0.55 + 0.4 * (1 - phase)
    for j in range(max(0, center - width), min(n, center + width + 1)):
        frame[j] = lerp_rgb(frame[j], tint, gain * (1 - abs(j - center) / width) ** 2)


class Stage:
    def __init__(self):
        self.last = {}
        self.fade = {}

    def paint(self, frame, idx, identity, now, level, motion, beat, layers=None):
        if identity is None:
            self.last.pop(idx, None)
            self.fade.pop(idx, None)
            return frame
        accent(frame, motion, beat, idx)
        if not layers:
            level *= 0.88 + 0.12 * (1 - beat % 1) ** 3
        if level < 1:
            frame = [(int(r * level), int(g * level), int(b * level)) for r, g, b in frame]
        previous, old = self.last.get(idx, (None, None))
        if previous != identity and old and len(old) == len(frame):
            fade = layers["fade"] if layers else 0.32
            self.fade[idx] = (now, old, 1.25 if previous[0] != identity[0] else fade)
        if idx in self.fade:
            start, source, duration = self.fade[idx]
            f = (now - start) / duration
            if f >= 1 or len(frame) != len(source):
                self.fade.pop(idx)
            else:
                w = f * f * (3 - 2 * f)
                rise = layers["rise"] if layers else 0
                if rise and previous[0] == identity[0]:
                    span = max(1, len(frame) - 1)
                    frame = [
                        lerp_rgb(a, b, smoothstep(f + rise * (0.5 - i / span) * 2 * f * (1 - f)))
                        for i, (a, b) in enumerate(zip(source, frame, strict=True))
                    ]
                else:
                    frame = [lerp_rgb(a, b, w) for a, b in zip(source, frame, strict=True)]
        self.last[idx] = (identity, frame)
        return frame
