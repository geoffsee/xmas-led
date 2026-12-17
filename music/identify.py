"""Song identity and a bounded clock correction.

A title from station metadata can select a prepared show. It does not by
itself prove where in the recording the broadcast is. Position still comes
from a measured clock. Corrections move at most ``SLEW_LIMIT`` seconds per
call so a bad match cannot jump the lights across the song.
"""

from __future__ import annotations

import re
from typing import Any

from music.catalog import Catalog
from music.choreography import show_id

SLEW_LIMIT = 0.35


def title_key(artist: str, title: str) -> str:
    text = f"{artist} {title}".lower()
    return re.sub(r"[^a-z0-9]+", "", text)


def slew(current: float, target: float, limit: float = SLEW_LIMIT) -> float:
    delta = float(target) - float(current)
    if delta > limit:
        return float(current) + limit
    if delta < -limit:
        return float(current) - limit
    return float(target)


def note_now_playing(
    music: dict[str, Any], track: dict[str, Any], catalog: Catalog | None = None
) -> None:
    """Record the station's current title. A catalog hit is availability, not sync."""
    music["title"] = str(track.get("title") or "")
    music["artist"] = str(track.get("artist") or "")
    music["track_id"] = str(track.get("track_id") or "")
    music["station_elapsed"] = track.get("elapsed")
    music["meta_error"] = ""
    music["prepared_id"] = ""
    if catalog is None:
        return
    # Avoid reading all the saved note data on each two-second station poll.
    key = show_id(music["artist"], music["title"])
    if catalog.path_for(key).is_file():
        music["prepared_id"] = key
        return
    document = match_show(catalog, music["artist"], music["title"])
    if document:
        music["prepared_id"] = str(document.get("recording_id") or "")


def match_show(catalog: Catalog, artist: str, title: str) -> dict[str, Any] | None:
    """Return the prepared document whose artist and title match, if any."""
    wanted = title_key(artist, title)
    if not wanted:
        return None
    for recording_id in catalog.list_ids():
        if recording_id.startswith("cue-"):
            continue
        document = catalog.load(recording_id)
        if not document:
            continue
        found = title_key(str(document.get("artist") or ""), str(document.get("title") or ""))
        if found and found == wanted:
            return document
    return None
