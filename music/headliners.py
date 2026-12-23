"""Compile the timed headline arrangements into an empty staging catalog."""

import argparse
import os
from pathlib import Path

from music.auto import template_analysis
from music.catalog import Catalog
from music.choreography import _compose, show_id
from music.midi import MidiLibrary, analysis_from_midi
from music.phrases import porch_cues
from music.production import optimize

ROOT = Path(__file__).resolve().parents[1]
PALETTES = {
    "holly": ["ef1016", "04964a"],
    "pine": ["04b168", "fafafa"],
    "ice": ["1656db", "99e9ff"],
    "ruby": ["ed0a0c", "ffffff"],
    "night": ["09182a", "041020"],
    "ember": ["450202", "0b0101"],
}
# Role, shared movement, score routing, accent, speed.
LOOKS = {
    "glint": ("phrase", "ornament", "quiet", "off", 1.2),
    "stars": ("break", "starfield", "quiet", "off", 0.85),
    "snow": ("break", "snowlock", "quiet", "off", 1.3),
    "glow": ("phrase", "tiplantern", "quiet", "off", 0.55),
    "gate": ("phrase", "curtain", "quiet", "off", 2.5),
    "step": ("verse", "marching", "split", "march", 1.8),
    "swing": ("verse", "seesaw", "answer", "relay", 2.2),
    "rock": ("chorus", "gravity", "together", "bounce", 2.5),
    "pass": ("verse", "climbring", "split", "relay", 2.5),
    "back": ("verse", "fallingring", "swap", "relay", 2.5),
    "keys": ("verse", "stackedrings", "split", "march", 1.7),
    "solo": ("verse", "seesaw", "split", "off", 1.25),
    "answer": ("verse", "seesaw", "swap", "off", 1.25),
    "echo": ("phrase", "seesaw", "answer", "off", 2.5),
    "spin": ("chorus", "counterrotate", "together", "off", 2.35),
    "skip": ("verse", "gravity", "answer", "off", 2.5),
    "jump": ("chorus", "gravity", "together", "off", 2.5),
    "tree": ("chorus", "stackedrings", "together", "mirror", 2.2),
    "toss": ("phrase", "lighttoss", "answer", "off", 2.5),
    "ride": ("phrase", "braid", "answer", "bells", 2.1),
    "wind": ("build", "freeze", "quiet", "off", 1),
    "sway": ("verse", "seesaw", "split", "off", 1.5),
    "drop": ("phrase", "fallingring", "swap", "bells", 2.3),
    "flight": ("chorus", "lighttoss", "together", "bells", 2.5),
    "cross": ("chorus", "mirrorwind", "split", "mirror", 2.45),
    "collision": ("chorus", "collision", "together", "off", 2.5),
    "fall": ("break", "drain", "quiet", "off", 1.45),
    "rise": ("build", "sharedclimb", "quiet", "off", 2.4),
    "lift": ("build", "unfurl", "answer", "off", 1.5),
    "chime": ("chorus", "fallingring", "split", "bells", 2.3),
    "float": ("phrase", "seesaw", "split", "off", 1.25),
    "arch": ("chorus", "curtain", "together", "off", 1.25),
    "bloom": ("finale", "frostbloom", "quiet", "off", 1.55),
    "parade": ("chorus", "marching", "answer", "march", 2.05),
    "stack": ("phrase", "stackedrings", "answer", "off", 1.65),
    "choir": ("chorus", "unfurl", "together", "mirror", 1.5),
    "nose": ("verse", "snowlock", "quiet", "nose", 1.4),
    "beacon": ("chorus", "lighttoss", "answer", "nose", 2.5),
    "glacier": ("chorus", "curtain", "together", "off", 2.5),
    "red": ("chorus", "curtain", "together", "off", 2.5),
    "ribbon": ("chorus", "mirrorwind", "answer", "off", 1.95),
    "fiesta": ("chorus", "colorswap", "together", "relay", 2.5),
    "crystal": ("chorus", "frostbloom", "swap", "bells", 1.75),
    "low": ("verse", "stackedrings", "swap", "march", 1.6),
    "high": ("phrase", "climbring", "split", "bells", 2.85),
    "sparks": ("chorus", "fountain", "answer", "off", 2.5),
    "burst": ("finale", "grandfinale", "quiet", "off", 1),
    "firework": ("finale", "grandfinale", "quiet", "off", 1),
    "bow": ("outro", "tiplantern", "quiet", "off", 0.75),
    "tips": ("outro", "jointbreathe", "quiet", "nose", 1.5),
    "vanish": ("outro", "starfield", "quiet", "off", 0.5),
    "hush": ("break", "solid", "quiet", "off", 1),
    "hide": ("break", "solid", "quiet", "off", 1),
    "hold": ("break", "solid", "quiet", "off", 1),
}
SPECIAL = {
    "red": "ruby",
    "firework": "ruby",
    "hush": "night",
    "hold": "ember",
    "hide": "night",
    "tips": "ember",
    "snow": "ice",
}
SWEEPS = {"rise": "rise", "cross": "cross", "fall": "fall", "stack": "rise", "drop": "fall"}


def sheets():
    lines = iter(
        line.strip()
        for line in (ROOT / "examples/headliners.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    )
    for header in lines:
        artist, title, duration, palette, theme, bpm = header.split("|")
        yield (artist, title, int(duration), palette, theme, int(bpm), next(lines).split())


def compile_sheet(sheet, library, *, saved_score=None, candidates=32, profile="cinematic"):
    artist, title, duration, palette, theme, bpm, tokens = sheet
    path = library.match(artist, title, duration) if library is not None else saved_score
    score = analysis_from_midi(path, duration, title, artist) if path else None
    if not score or abs(duration / score["native_duration"] - 1) > 0.15:
        score = template_analysis({"artist": artist, "title": title, "duration": duration})
        beats = [i * 60 / bpm for i in range((duration * bpm + 59) // 60)]
        score.update(beats=beats, downbeats=beats[::4], notes=[])
        score["tempo"]["bpm"] = bpm
        path = None
    beats = score["beats"]
    cues = []
    for i, token in enumerate(tokens):
        stamp, look = token.split(":")
        t = int(stamp)
        name = look.rstrip("+")
        role, mode, parts, motion, speed = LOOKS[name]
        colors = PALETTES[SPECIAL.get(name, palette)]
        if look.endswith("+"):
            colors = colors[::-1]
            parts = {"split": "swap", "swap": "split"}.get(parts, parts)
        beat = min(range(len(beats)), key=lambda j: abs(beats[j] - t))
        # Keep short rests exact. Align other entrances to nearby score beats.
        at = beats[beat] if abs(beats[beat] - t) < 0.35 and role != "break" else t
        cues.append(
            {
                "beat": beat,
                "at": at,
                "label": f"{theme} · {name.title()} {i + 1}",
                "role": role if i else "intro",
                "left": mode,
                "right": mode,
                "colors": colors,
                "parts": parts,
                "motion": motion,
                "speed": speed,
                "sweep": SWEEPS.get(name, "off"),
            }
        )
    show = _compose(score, porch_cues(artist, title, cues))
    show.update(
        compiler="choreography-v1",
        recording_id=show_id(artist, title),
        score_file=path.name if path else "",
        headliner=theme,
    )
    return optimize(show, score, candidates, profile, authored=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    catalog = Catalog(args.output)
    library = MidiLibrary(os.getenv("XMAS_LED_MIDI") or ROOT / "midi")
    for sheet in sheets():
        show = compile_sheet(sheet, library)
        catalog.save(show["recording_id"], show, replace=False)
        print(sheet[0], sheet[1], len(show["cues"]), show["score_file"] or "station timing")
        if show["artist"] == "José Feliciano":
            alias = "Jose Feliciano"
            key = show_id(alias, show["title"])
            catalog.save(key, dict(show, artist=alias, recording_id=key), replace=False)


if __name__ == "__main__":
    main()
