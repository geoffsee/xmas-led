"""Build a playable show from the station's current track.

A hand-made chart is used when one is in the catalog. Otherwise the song's
duration is split into a familiar intro, verse, chorus, and break shape and
compiled with the existing modes. The playhead starts at the station's
elapsed time. This is a structural guess, not a transcription of the record.
"""

from __future__ import annotations

import math
from typing import Any

from music.breaks import is_break_title, song_ended
from music.catalog import Catalog
from music.compile import compile_analysis
from music.identify import note_now_playing, slew
from music.midi import MidiLibrary, analysis_from_midi
from music.performance import direct
from music.show import activate_show, pause_transport

# Fractions of the song. Each span stays longer than the one-second clip floor.
FORM = (
    (0.00, 0.07, "intro", "Intro"),
    (0.07, 0.22, "verse", "Verse"),
    (0.22, 0.38, "chorus", "Chorus"),
    (0.38, 0.52, "verse", "Verse"),
    (0.52, 0.66, "chorus", "Chorus"),
    (0.66, 0.74, "break", "Break"),
    (0.74, 0.82, "build", "Build"),
    (0.82, 0.94, "chorus", "Chorus"),
    (0.94, 1.00, "outro", "Outro"),
)
BPM = 104.0


def duration_seconds(value: Any) -> float:
    """Station durations are seconds, or milliseconds when the number is huge."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 210.0
    if seconds > 2000:
        seconds = seconds / 1000.0
    if seconds < 45:
        return 210.0
    return min(seconds, 600.0)


def template_analysis(track: dict[str, Any]) -> dict[str, Any]:
    duration = duration_seconds(track.get("duration"))
    beat = 60.0 / BPM
    beats: list[float] = []
    cursor = 0.0
    while cursor < duration - 0.01:
        beats.append(round(cursor, 4))
        cursor += beat
    sections = [
        {
            "start": round(start * duration, 4),
            "end": round(end * duration, 4),
            "role": role,
            "label": label,
        }
        for start, end, role, label in FORM
    ]
    return {
        "confidence": 0.7,
        "partial": True,
        "recording": {
            "title": str(track.get("title") or ""),
            "artist": str(track.get("artist") or ""),
            "duration": duration,
            "source": "station-template",
        },
        "tempo": {"bpm": BPM, "confidence": 0.4},
        "meter": {"beats_per_bar": 4, "confidence": 0.4},
        "key": {"tonic": "C", "mode": "major", "confidence": 0.2},
        "beats": beats,
        "downbeats": beats[::4],
        "sections": sections,
    }


def _position(track: dict[str, Any], duration: float) -> float | None:
    """Where to start, or None when this history row is already over."""
    try:
        elapsed = float(track.get("elapsed") or 0.0)
    except (TypeError, ValueError):
        elapsed = 0.0
    if elapsed > duration + 15:
        return None
    return min(max(0.0, elapsed), max(0.0, duration - 1.0))


def _enter_break(music: dict[str, Any], arrangement: dict[str, Any], now: float) -> None:
    """Stop the chart and hold a slow cane until the next song."""
    music["on_break"] = True
    music["score_file"] = ""
    music["finished"] = True
    music["operating_mode"] = "choreographed"
    music["override_mode"] = "candycane"
    music["override_speed"] = 0.4
    music["suspended"] = False
    if arrangement.get("playing"):
        pause_transport(arrangement, now)


def _correct_station_clock(arrangement: dict[str, Any], track: dict[str, Any], now: float) -> None:
    """Nudge the free-running station clock without moving the user's offset."""
    clock = arrangement.get("clock") or {}
    if (
        not arrangement.get("playing")
        or clock.get("source") != "external"
        or clock.get("follow") != "free"
    ):
        return
    updated = clock.get("updated_at")
    if updated is None:
        return
    try:
        elapsed = float(track.get("elapsed"))
    except (TypeError, ValueError):
        return
    if not math.isfinite(elapsed) or elapsed < 0:
        return
    # Compare before sync_offset and playhead clamping (e.g. a delayed intro).
    current = clock["position"] + max(0.0, now - updated) * clock["rate"]
    if abs(elapsed - current) > 0.15:
        clock["position"] = slew(current, elapsed)
        clock["updated_at"] = now


def adopt_station_track(
    music: dict[str, Any],
    arrangement: dict[str, Any],
    track: dict[str, Any],
    catalog: Catalog | None,
    now: float,
    allowed_modes: set[str] | frozenset[str] | tuple[str, ...],
    library: MidiLibrary | None = None,
) -> bool:
    """Load a show for a new on-air track. Returns True when the timeline changes."""
    note_now_playing(music, track, catalog)
    if not music.get("autonomous") or music.get("manual_hold") or not music.get("auto_show", True):
        return False
    track_id = str(track.get("track_id") or "") or f"{music.get('artist')}|{music.get('title')}"
    titled = is_break_title(str(music.get("title") or ""), str(music.get("artist") or ""))
    ended = song_ended(track)
    if titled or (ended and arrangement.get("clips")):
        if music.get("on_break") and music.get("station_track") == track_id:
            return False
        _enter_break(music, arrangement, now)
        music["station_track"] = track_id
        return True
    if music.get("station_track") == track_id and arrangement.get("clips"):
        if music.get("station_show") and not music.get("on_break") and not music.get("finished"):
            _correct_station_clock(arrangement, track, now)
        return False
    prepared = (
        catalog.load(str(music.get("prepared_id") or ""))
        if catalog and music.get("prepared_id")
        else None
    )
    analysis = None
    score_file = ""
    if prepared and prepared.get("compiler") == "choreography-v1" and track.get("duration"):
        # The same recording may have a shorter radio edit. Scale all cue
        # boundaries together instead of cutting off its finale.
        target = duration_seconds(track["duration"])
        ratio = target / prepared["duration"]
        if ratio != 1 and (
            not 0.8 <= ratio <= 1.2 or any(c["duration"] * ratio <= 1 for c in prepared["clips"])
        ):
            prepared = None
        elif ratio != 1:
            for clip in prepared["clips"]:
                end = (clip["start"] + clip["duration"]) * ratio
                clip["start"] *= ratio
                clip["duration"] = math.nextafter(end - clip["start"], 0.0)
            for section in prepared["sections"]:
                section["start"] *= ratio
                section["end"] *= ratio
            for note in prepared["notes"]:
                note["t"] *= ratio
            prepared["beats"] = [b * ratio for b in prepared.get("beats", [])]
            prepared["duration"] = target
            if prepared["bpm"]:
                prepared["bpm"] /= ratio

    if prepared and prepared.get("clips"):
        show = prepared
        score_file = prepared.get("score_file", "")
        if library and score_file and not show.get("native_duration"):
            show["native_duration"] = library.saved_duration(score_file)
        duration = duration_seconds(prepared.get("duration") or track.get("duration"))
    else:
        duration = duration_seconds(track.get("duration"))
        if library is not None:
            matched = library.match(
                str(music.get("artist") or ""), str(music.get("title") or ""), duration
            )
            if matched is not None:
                analysis = analysis_from_midi(
                    matched, duration, str(music.get("title") or ""), str(music.get("artist") or "")
                )
                if analysis is not None:
                    score_file = matched.name
        if analysis is None:
            analysis = template_analysis(track)
        show = compile_analysis(analysis, allowed_modes=allowed_modes)
        duration = float(show["duration"])
    position = _position(track, duration)
    if position is None:
        # A history row that already ended must not replace a show that is on.
        # With nothing loaded yet, a matched score still takes the timeline and
        # parks on its last second instead of leaving the factory loop up.
        if music.get("station_track") or not score_file:
            return False
        position = max(0.0, duration - 1.0)
    performance = direct(show, analysis, allowed_modes)
    activate_show(
        arrangement,
        music,
        {"show": show, "position": position, "loop": False},
        now,
        allowed_modes,
    )
    arrangement["performance"] = performance
    music["station_track"] = track_id
    # activate_show seeks to an absolute playhead. Station times are raw
    # positions, so apply the configured offset from the very first frame.
    arrangement["clock"]["position"] = position
    music["station_show"] = True
    music["auto_show"] = True
    music["on_break"] = False
    music["score_file"] = score_file
    return True
