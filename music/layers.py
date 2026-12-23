"""Lightweight station playback of the layer envelopes saved by the optimizer."""

import math

from effects.helpers import lerp_rgb
from music.scorepaint import paint_notes

SILVER = (224, 224, 224)
MINT = (32, 185, 118)


def composite(frame, d, notes, time, port, voice):
    plan = d["section"]["layers"]
    local = d["local"]
    span = max(0.001, d["span_beats"])
    u = min(1, max(0, local / span))
    n = len(frame)
    body = min(1, plan["body"] * (1 + 0.38 * plan["swell"] * (2 * u - 1)))
    wash = plan["wash"]
    tint = SILVER if plan["modulation"] else MINT
    base = tuple(int(c * wash) for c in tint)
    frame = [
        (max(base[0], int(r * body)), max(base[1], int(g * body)), max(base[2], int(b * body)))
        for r, g, b in frame
    ]
    # Drifting points follow the phrase contour. Reprises trade sides.
    voice = voice ^ plan["flip"]
    for j in range(plan["sparks"]):
        phase = j * 0.618034 + voice * 0.32
        y = (phase + (plan["rise"] or -0.35) * u) % 1
        i = round(y * (n - 1))
        gain = 0.28 * (0.5 + 0.5 * math.cos(math.tau * (phase + local / 4))) ** 3
        frame[i] = lerp_rgb(frame[i], SILVER, gain)
    if plan["fill"] and span - local < 2:
        center = (1 - (span - local) / 2) ** 2
        for i in range(max(0, int(center * n) - 9), min(n, int(center * n) + 10)):
            frame[i] = lerp_rgb(frame[i], SILVER, 0.45 * max(0, 1 - abs(i - center * n) / 10))
    if notes:
        paint_notes(frame, notes, time, port_idx=port, layers=plan)
    return frame
