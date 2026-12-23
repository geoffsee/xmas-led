"""Beat timing and paired movement for automatic station playback."""

from bisect import bisect_right
from collections import Counter

from effects import render_effect
from effects.duet import GESTURES
from effects.helpers import smoothstep
from effects.porch import SCENES
from music.choreography import _compose
from music.layers import composite
from music.phrases import compose
from music.production import SUBSTITUTE, dress_live
from music.scorepaint import paint_notes
from music.stage import scene_at


def direct(show, analysis, allowed):
    """Arrange fresh scores only. Saved cues keep their routing and effects."""
    duration = show["duration"]
    source = analysis or show
    beats = source.get("beats") or []
    if len(beats) < 2 or not 50 <= len(beats) * 60 / duration <= 195:
        bpm = show.get("bpm") or 104
        if not 50 <= bpm <= 195:
            bpm = 104
        beats = [
            i * 60 / bpm
            for i in range(int(duration * bpm / 60) + 1)
            if i * 60 / bpm < duration - 0.01
        ]
    if analysis is not None and set(GESTURES) <= set(allowed):
        instruments = Counter(n["kind"] for n in analysis.get("notes", []))
        cues = compose(dict(show, beats=beats, instruments=instruments))
        if cues and all(c["left"] in allowed for c in cues):
            score = dict(analysis, beats=beats, notes=analysis.get("notes", []))
            compiled = _compose(score, cues)
            if set(SUBSTITUTE.values()) <= set(allowed):
                dress_live(compiled, score)
            for key in ("clips", "sections", "notes", "events"):
                show[key] = compiled[key]
            show["generated"] = True
    native = source.get("native_duration")
    broad = bool(
        show.get("generated")
        and (show.get("partial") or (native and abs(duration / native - 1) > 0.15))
    )
    chorus = 0
    if show.get("generated"):
        for section in show["sections"]:
            if section["role"] == "chorus":
                section["energy"] = min(1, 0.76 + 0.12 * chorus)
                chorus += 1
    return {"beats": beats, "broad": broad, "generated": bool(show.get("generated"))}


def beat_at(grid, t):
    i = max(0, min(len(grid) - 2, bisect_right(grid, t) - 1))
    return i + (t - grid[i]) / max(0.001, grid[i + 1] - grid[i])


def tempo_at(arr, t, default):
    grid = arr.get("performance", {}).get("beats", [])
    if len(grid) < 2:
        return default
    i = max(0, min(len(grid) - 2, bisect_right(grid, t) - 1))
    return 60 / max(0.001, grid[i + 1] - grid[i])


def station_scene(arr, t, length, features, beat, locked):
    label, level, motion = scene_at(arr["sections"], t, length)
    perf = arr.get("performance")
    section = next((s for s in arr["sections"] if s["start"] <= t < s["end"]), None)
    if not perf or not section:
        return label, level, motion, beat, None
    grid = perf["beats"]
    position = beat_at(grid, t)
    entrance = beat_at(grid, section["start"])
    if perf["generated"]:
        level *= section.get("energy", 1)
        if section["role"] == "build":
            level *= 0.24 + 0.76 * smoothstep((section["end"] - t) / 0.55)
    if perf["broad"] and features and not features.get("speech"):
        level *= 0.72 + 0.28 * min(1, features.get("rms", 0) * 5)
    direction = {
        "section": section,
        "generated": perf["generated"],
        "broad": perf["broad"],
        "local": position - entrance,
        "span_beats": beat_at(grid, section["end"]) - entrance,
        "elapsed": t - section["start"],
    }
    return label, level, motion, beat if locked else position, direction


def render_port(plan, n, t, idx, solid, fx, notes, direction=None, rng=None):
    mode = plan["mode"]
    speed = plan["speed"]
    clock = t
    voice = idx
    if direction:
        section = direction["section"]
        if direction["broad"]:
            # An unreliable score can still drive phrases without false note hits.
            notes = []
        if direction["generated"]:
            clock = direction["elapsed"]
        if mode in SCENES:
            # Fit one complete gesture to this cue, including tempo changes.
            clock = 8 * direction["local"] / max(0.001, direction["span_beats"])
            speed = 1
        elif mode in GESTURES:
            clock = direction["local"]
            if direction["generated"]:
                speed = 1
                if mode == "fountain" or (mode == "gravity" and section["role"] == "chorus"):
                    voice = 0
                if mode in ("grandfinale", "freeze"):
                    # Fit the hold and release inside even a short radio edit.
                    clock = 8 * direction["elapsed"] / (section["end"] - section["start"])
    frame = render_effect(mode, n, clock, speed, voice, solid, fx=fx, rng=rng)
    if direction and section.get("layers") and frame:
        return composite(frame, direction, notes, t, idx, voice)
    if mode not in SCENES and notes and plan["effect_time"] is not None:
        paint_notes(frame, notes, t, port_idx=idx)
    return frame
