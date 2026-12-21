"""Compile the bundled cue sheets without overwriting local shows."""

import json
import os
from pathlib import Path

from music.catalog import Catalog
from music.choreography import author, show_id
from music.midi import MidiLibrary


def main():
    root = Path(__file__).resolve().parent.parent
    library = MidiLibrary(os.getenv("XMAS_LED_MIDI") or root / "midi")
    catalog = Catalog(root / "shows")
    if not library.scan():
        raise SystemExit("No MIDI files found. Unpack the score library or set XMAS_LED_MIDI.")
    playlist = json.loads((root / "examples" / "rotation.json").read_text(encoding="utf-8"))
    failures = 0
    for song in playlist:
        name = f"{song['artist']} — {song['title']}"
        if catalog.path_for(show_id(song["artist"], song["title"])).exists():
            print(f"Keeping {name}")
            continue
        try:
            result = author("save_choreography", song, library, catalog, legacy_grid=True)
        except ValueError as exc:
            print(f"Skipped {name} ({exc})")
            failures += 1
        else:
            print(f"Saved {name} with {result['notes']} hits")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
