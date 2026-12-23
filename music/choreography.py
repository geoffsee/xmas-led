"""Compile agent-authored cues against the controller's MIDI library."""

from __future__ import annotations

import hashlib
import math
import re
from bisect import bisect_right
from collections import Counter

from effects import MODES
from music.compile import compile_analysis, validate_program
from music.midi import analysis_from_midi
from music.production import optimize
from music.stage import LEVELS, MOTIONS

SWEEPS = ("off", "rise", "fall", "cross")
PARTS = ("together", "split", "swap", "answer", "quiet")


def show_id(artist, title):
    key = "|".join("".join(c for c in s.casefold() if c.isalnum()) for s in (artist, title))
    return "cue-" + hashlib.sha256(key.encode()).hexdigest()[:24]


def _number(value, low, high, name):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return float(value)


def _text(obj, name):
    value = obj.get(name)
    if not isinstance(value, str) or not any(c.isalnum() for c in value) or len(value) > 180:
        raise ValueError(f"Invalid {name}")
    return value.strip()


def _compose(analysis, cues):
    """Use the same piecewise timing map for both lanes and every note."""
    beats = analysis["beats"]
    duration = analysis["recording"]["duration"]
    if not isinstance(cues, list) or not 1 <= len(cues) <= 128:
        raise ValueError("Provide 1 to 128 cues")
    grid, times = [], []
    for cue in cues:
        if not isinstance(cue, dict):
            raise ValueError("Each cue must be an object")
        beat = cue.get("beat")
        if type(beat) is not int or not 0 <= beat < len(beats):
            raise ValueError("Beat index outside the MIDI grid")
        at = _number(cue.get("at", beats[beat]), 0, duration, "at")
        if not grid and (beat or at):
            raise ValueError("Start at beat 0 and time 0")
        if grid and (beats[beat] <= grid[-1] or at - times[-1] < 1):
            raise ValueError("Cues must advance in beat order and be at least one second apart")
        if set(cue) - {
            "role",
            "motion",
            "label",
            "beat",
            "at",
            "parts",
            "left",
            "right",
            "speed",
            "sweep",
            "colors",
        }:
            raise ValueError("Unknown cue property")
        if (
            cue.get("role", "phrase") not in tuple(LEVELS)
            or cue.get("motion", "off") not in MOTIONS
        ):
            raise ValueError("Invalid lighting role or motion")
        if cue.get("sweep", "off") not in SWEEPS:
            raise ValueError("Unknown sweep")
        if cue.get("parts", "together") not in PARTS:
            raise ValueError("Unknown note routing")
        grid.append(beats[beat])
        times.append(at)
    if duration - times[-1] < 1:
        raise ValueError("The last cue must last at least one second")
    grid.append(duration)
    times.append(duration)
    show = compile_analysis(analysis)
    show.update(
        bpm=round(60 / beats[1], 3) if len(beats) > 1 else None,
        clips=[],
        sections=[],
        events=[],
        audio_path="",
        cues=cues,
        native_duration=analysis.get("native_duration"),
        beats=[],
    )
    notes = []
    for i, cue in enumerate(cues):
        start, end = times[i : i + 2]
        show["beats"].extend(
            start + (b - grid[i]) * (end - start) / (grid[i + 1] - grid[i])
            for b in beats[cue["beat"] : cues[i + 1]["beat"] if i + 1 < len(cues) else None]
        )
        show["sections"].append(
            {
                "label": _text(cue, "label"),
                "role": cue.get("role", "phrase"),
                "motion": cue.get("motion", "off"),
                "start": start,
                "end": end,
            }
        )
        colors = cue.get("colors", ["b81e28", "087859"])
        if (
            not isinstance(colors, list)
            or len(colors) != 2
            or not all(isinstance(c, str) and re.fullmatch("[a-fA-F0-9]{6}", c) for c in colors)
        ):
            raise ValueError("Expected two hex colors without #")
        sweep = cue.get("sweep", "off")
        if sweep != "off":
            # A moving gold band on the first beat of each four-beat group.
            for t in beats[cue["beat"] :: 4]:
                if t >= grid[i + 1]:
                    break
                hit = start + (t - grid[i]) * (end - start) / (grid[i + 1] - grid[i])
                notes.append({"t": hit, "d": 0.4, "kind": "sweep", "direction": sweep, "v": 1.0})
        # Avoid a one-ULP overlap when the timeline adds start and duration.
        span = end - start
        if start + span > end:
            span = math.nextafter(span, 0.0)
        for port, field in enumerate(("left", "right"), 1):
            mode = cue.get(field)
            if not isinstance(mode, str) or mode not in MODES or mode == "alternate":
                raise ValueError(f"Invalid {field} effect")
            show["clips"].append(
                {
                    "id": f"cue{i}-{port}",
                    "start": start,
                    "duration": span,
                    "port": str(port),
                    "mode": mode,
                    "color": list(bytes.fromhex(colors[port - 1])),
                    "speed": _number(cue.get("speed", 1), 0.1, 3, "speed"),
                }
            )
    for note in analysis["notes"]:
        t = note["t"]
        if not 0 <= t < duration:
            continue
        i = bisect_right(grid, t) - 1
        parts = cues[i].get("parts", "together")
        if parts == "quiet":
            continue
        stretch = (times[i + 1] - times[i]) / (grid[i + 1] - grid[i])
        hit = dict(
            note,
            t=round(times[i] + (t - grid[i]) * stretch, 4),
            d=min(0.4, max(0.05, note["d"] * stretch)),
        )
        if parts in ("split", "swap"):
            melody_port = 1 if parts == "split" else 2
            hit["port"] = melody_port if note["kind"] == "melody" else 3 - melody_port
        elif parts == "answer":
            hit["port"] = 1 + ((bisect_right(beats, t) - 1) // 4) % 2
        if "hold" in hit:
            hit["hold"] *= stretch
        notes.append(hit)
    show["notes"] = sorted(notes, key=lambda n: n["t"])
    errors = validate_program(show["clips"], show["events"])
    if errors:
        raise ValueError("; ".join(errors))
    return show


def author(action, args, library, catalog, *, generated=False, legacy_grid=False):
    artist, title = _text(args, "artist"), _text(args, "title")
    key = show_id(artist, title)
    duration = _number(args["duration"], 45, 600, "duration") if "duration" in args else 0
    path = library.match(artist, title, duration if generated else 0)
    if not path:
        raise ValueError("No matching MIDI in the controller library")
    analysis = analysis_from_midi(path, duration, title, artist)
    if not analysis or not analysis["beats"]:
        raise ValueError("Could not read the MIDI grid")
    if legacy_grid:
        # The packaged sheets were numbered against a constant initial tempo.
        span = analysis["recording"]["duration"]
        step = 60 / analysis["tempo"]["bpm"] * span / analysis["native_duration"]
        analysis["beats"] = [round(i * step, 4) for i in range(2000) if i * step < span - 0.01]
    summary = {
        "artist": artist,
        "title": title,
        "score": path.name,
        "recording_id": key,
        "duration": analysis["recording"]["duration"],
    }
    if action == "inspect_midi":
        saved = catalog.load(key)
        return dict(
            summary,
            beats=analysis["beats"],
            sections=analysis["sections"],
            instruments=dict(Counter(n["kind"] for n in analysis["notes"])),
            saved_cues=saved["cues"] if saved else [],
        )
    if action != "save_choreography":
        raise ValueError("Unknown authoring action")
    show = _compose(analysis, args.get("cues"))
    show.update(recording_id=key, score_file=path.name, compiler="choreography-v1")
    if generated:
        show["generated"] = True
        optimize(show, analysis, candidates=4)
    result = dict(summary, sections=show["sections"], notes=len(show["notes"]), saved=False)
    if type(args.get("preview", False)) is not bool or type(args.get("replace", False)) is not bool:
        raise ValueError("preview and replace must be booleans")
    if not args.get("preview", False):
        try:
            catalog.save(key, show, replace=args.get("replace", False))
        except FileExistsError as exc:
            raise ValueError("Show already exists. Inspect it before using replace=true") from exc
        result["saved"] = True
    return result
