"""Render a self-contained comparison without opening any sockets."""

import argparse
import base64
import json
import math
import os
import random
from copy import deepcopy
from pathlib import Path

from effects import MODE_LABELS, MODES, fresh_fx
from music.auto import template_analysis
from music.catalog import Catalog
from music.choreography import show_id
from music.compile import compile_analysis
from music.midi import MidiLibrary, analysis_from_midi
from music.performance import direct, render_port, station_scene
from music.show import ports_for_frame
from music.stage import Stage
from pi.pixel_output import GentleOutput, rgb_bytes


def frames(show, fps, speed=0.8):
    stage = Stage()
    palette = GentleOutput()
    fx = fresh_fx()
    rng = random.Random(7)
    data = bytearray()
    steps = math.ceil(20 / fps)
    for k in range(math.ceil(show["duration"] * fps)*steps):
        now = k / (fps*steps)
        t = min(now + GentleOutput.PERIOD, show["duration"] - 0.001)
        label, level, motion, beat, d = station_scene(
            show, t, show["duration"], {}, t * (show.get("bpm") or 104) / 60, False
        )
        plans = ports_for_frame(
            manual_mode="solid",
            base_speed=speed,
            playhead=t,
            playing=True,
            loop=False,
            clips=show["clips"],
            events=[],
            clock_source="external",
            override_mode=None,
            override_speed=None,
        )
        rendered = []
        for idx, n in enumerate((150, 149)):
            p = plans[str(idx + 1)]
            f = render_port(p, n, t, idx, p["color"] or (255, 255, 255), fx, show["notes"], d, rng)
            f = stage.paint(
                f,
                idx,
                ("demo", label, d["section"]["start"] if d else None),
                now,
                level,
                motion,
                beat,
                d["section"].get("layers") if d else None,
            )
            rendered.append(f)
        guarded = palette.apply(rendered, now)
        if k % steps == 0:
            for f in guarded:
                data.extend(rgb_bytes(f, "RGB"))
    return base64.b64encode(data).decode()


def comparison(track, library, catalog, fps):
    artist, title, duration = track
    show = catalog.load(show_id(artist, title))
    analysis = None
    if not show:
        path = library.match(artist, title, duration)
        analysis = analysis_from_midi(path, duration, title, artist) if path else None
        if not analysis:
            analysis = template_analysis({"artist": artist, "title": title, "duration": duration})
        show = compile_analysis(analysis)
    if show.get("score_file") and not show.get("native_duration"):
        show["native_duration"] = library.saved_duration(show["score_file"])
    after = deepcopy(show)
    after["performance"] = direct(after, analysis, MODES)
    for section in after["sections"]:
        modes = dict.fromkeys(
            MODE_LABELS[c["mode"]] for c in after["clips"] if c["start"] == section["start"]
        )
        section["look"] = " / ".join(modes)
    return {
        "artist": artist,
        "title": title,
        "duration": show["duration"],
        "fps": fps,
        "sections": after["sections"],
        "before": frames(show, fps),
        "after": frames(after, fps),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--song",
        nargs=3,
        metavar=("ARTIST", "TITLE", "SECONDS"),
        action="append",
        help="Repeat to include multiple tracks in one rehearsal",
    )
    parser.add_argument("--output", type=Path, default=Path(".cache/rehearsal.html"))
    parser.add_argument("--fps", type=int, default=20, choices=range(1, 61))
    args = parser.parse_args()
    tracks = []
    for artist, title, seconds in args.song or [("Demo", "Winter Lights", "60")]:
        try:
            seconds = float(seconds)
        except ValueError:
            parser.error("Duration must be numeric")
        if not 45 <= seconds <= 600:
            parser.error("Duration must be 45–600 seconds")
        tracks.append((artist, title, seconds))
    library = MidiLibrary(os.getenv("XMAS_LED_MIDI") or "midi")
    template = Path(__file__).with_suffix(".html").read_text()
    catalog = Catalog("shows")
    songs = [comparison(track, library, catalog, args.fps) for track in tracks]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(template.replace("__DATA__", json.dumps(songs).replace("<", r"\u003c")))
    print(args.output.resolve())


if __name__ == "__main__":
    main()
