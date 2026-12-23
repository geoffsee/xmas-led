"""Rebuild the station catalog using the original MIDI files and current choreography."""

import argparse
import json
import os
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from music.catalog import Catalog
from music.choreography import _compose, show_id
from music.headliners import ROOT, compile_sheet, sheets
from music.midi import analysis_from_midi
from music.phrases import compose
from music.production import PROFILES, optimize


def rebuild(old, scores, headlines, legacy, candidates, profile):
    key = old.get("recording_id")
    if old.get("compiler") != "choreography-v1":
        return None
    unmarked = legacy and old.get("score_file") and "beats" not in old
    if not (old.get("headliner") or old.get("generated") or unmarked):
        return None
    artist, title = old["artist"], old["title"]
    if key != show_id(artist, title):
        raise ValueError(f"Unexpected recording ID for {artist} / {title}")
    name = old.get("score_file")
    path = scores.get(name) if name else None
    if name and not path:
        raise ValueError(f"Missing or ambiguous MIDI file {name}")
    if old.get("headliner"):
        if key not in headlines:
            raise ValueError(f"No cue sheet for {artist} / {title}")
        sheet = headlines[key]
        show = compile_sheet(sheet, None, saved_score=path, candidates=candidates, profile=profile)
        if name and show["score_file"] != name:
            raise ValueError(f"Cannot reproduce headliner score {name}")
        return dict(show, artist=artist, title=title, recording_id=key)
    analysis = analysis_from_midi(path, old["duration"], title, artist) if path else None
    if not analysis:
        raise ValueError(f"Cannot read score for {key}")
    cues = compose(
        {
            "artist": artist,
            "title": title,
            "duration": old["duration"],
            "beats": analysis["beats"],
            "sections": analysis["sections"],
            "instruments": Counter(n["kind"] for n in analysis["notes"]),
        }
    )
    # _compose checks beat order, timing, effects and overlap on both ports.
    show = _compose(analysis, cues)
    optimize(show, analysis, candidates, profile)
    return dict(show, generated=True, compiler="choreography-v1", recording_id=key, score_file=name)


def regenerate(
    root,
    midi,
    *,
    apply=False,
    legacy=False,
    candidates=32,
    profile="cinematic",
    song=None,
    report=None,
):
    files = sorted(root.glob("*.json"))
    if not files:
        raise ValueError(f"No shows in {root}")
    scores = {}
    for path in midi.rglob("*"):
        if path.suffix.lower() in (".mid", ".midi") and path.is_file():
            scores[path.name] = path if path.name not in scores else None
    headlines = {}
    for sheet in sheets():
        artist, title = sheet[:2]
        headlines[show_id(artist, title)] = sheet
        if artist == "José Feliciano":
            headlines[show_id("Jose Feliciano", title)] = sheet

    counts = Counter()
    changes = []
    results = []
    with tempfile.TemporaryDirectory() as temp:
        stage = Catalog(temp)
        for file in files:
            raw = file.read_bytes()
            old = json.loads(raw)
            if song and song.casefold() not in old.get("title", "").casefold():
                continue
            new = rebuild(old, scores, headlines, legacy, candidates, profile)
            if new is None:
                counts["preserved"] += 1
                continue
            if new["recording_id"] != file.stem:
                raise ValueError(f"Filename does not match recording ID at {file}")
            results.append(
                {
                    "id": file.stem,
                    "artist": new["artist"],
                    "title": new["title"],
                    **new["production"],
                }
            )
            if new == old:
                counts["unchanged"] += 1
                continue
            stage.save(file.stem, new, replace=False)
            changes.append((file, raw))
            counts["headliners" if new.get("headliner") else "generated"] += 1
        if song and not results:
            raise ValueError("No eligible shows matched the title")
        if report:
            if report.suffix.lower() != ".json" or report.is_symlink():
                raise ValueError("Use a regular .json path for the quality report")
            if report.resolve().parent == root.resolve():
                raise ValueError("Keep reports outside the show catalog")
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")
        if apply and changes:
            backup = Path(tempfile.mkdtemp(prefix="shows-before-", dir=root.parent))
            print(f"Backup {backup}", flush=True)
            for file, raw in changes:
                if file.read_bytes() != raw:
                    raise ValueError(f"Changed during regeneration: {file}")
                shutil.copy2(file, backup / file.name)
            catalog = Catalog(root)
            for file, raw in changes:
                if file.read_bytes() != raw:
                    raise ValueError(f"Changed during regeneration: {file}")
                catalog.save(file.stem, json.loads(stage.path_for(file.stem).read_bytes()))
    print("Applied" if apply else "Dry run", dict(counts), "changes", len(changes))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shows", type=Path, default=ROOT / "shows")
    parser.add_argument(
        "--midi", type=Path, default=Path(os.getenv("XMAS_LED_MIDI") or ROOT / "midi")
    )
    parser.add_argument("--apply", action="store_true", help="Back up and replace changed charts")
    parser.add_argument(
        "--include-legacy",
        action="store_true",
        help="Also regenerate unmarked MIDI charts without a saved beat grid",
    )
    parser.add_argument("--profile", choices=PROFILES, default="cinematic")
    parser.add_argument(
        "--candidates", type=int, default=32, help="1 to 256, including the baseline"
    )
    parser.add_argument("--song", help="Case-insensitive title substring")
    parser.add_argument(
        "--quality-report", type=Path, help="Write per-song analysis and scores as JSON"
    )
    args = parser.parse_args()
    try:
        regenerate(
            args.shows,
            args.midi,
            apply=args.apply,
            legacy=args.include_legacy,
            candidates=args.candidates,
            profile=args.profile,
            song=args.song,
            report=args.quality_report,
        )
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(1, f"Regeneration stopped: {exc}\n")


if __name__ == "__main__":
    main()
