"""Offline entry point: WAV file in, playable show JSON out."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from music.analyze import analyze_wav
from music.catalog import Catalog
from music.compile import compile_analysis, validate_program


def prepare_wav(
    path: str | Path,
    *,
    title: str = "",
    artist: str = "",
) -> dict:
    analysis = analyze_wav(path, title=title, artist=artist)
    show = compile_analysis(analysis)
    show["analysis"] = analysis
    errors = validate_program(show["clips"], show["events"])
    if errors:
        raise RuntimeError("; ".join(errors))
    return show


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile a WAV file into a two-lane lighting show")
    parser.add_argument("audio", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument("--title", default="")
    parser.add_argument("--artist", default="")
    parser.add_argument("--catalog", type=Path, help="Directory of prepared shows")
    args = parser.parse_args(argv)
    show = prepare_wav(args.audio, title=args.title, artist=args.artist)
    if args.catalog:
        Catalog(args.catalog).save(show["recording_id"], show)
    text = json.dumps(show, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
