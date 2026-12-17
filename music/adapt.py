"""Adapt song-analysis artifacts into the version 1 analysis document.

The music repository writes ``foundation.json`` from madmom (beat times,
downbeats, ``pulse_bpm``, ``key_top2``) and optional ``chords_lv.json`` cells.
This module does not import madmom. It only reads those JSON shapes.
"""

from __future__ import annotations

from typing import Any

from music.contract import normalize_analysis, recording_id


def parse_key_label(label: str) -> tuple[str, str, float]:
    """``"C major"`` / ``"A minor"`` / ``"F#min"`` -> tonic, mode, unused confidence."""
    text = " ".join(str(label or "").replace("_", " ").split())
    if not text:
        return "", "", 0.0
    lowered = text.lower()
    mode = "minor" if "min" in lowered else "major" if "maj" in lowered else ""
    tonic = text.split()[0]
    if mode and tonic.lower().endswith("min") and " " not in text:
        tonic = tonic[:-3]
        mode = "minor"
    return tonic, mode, 0.0


def chords_from_cells(document: dict[str, Any] | None) -> list[dict[str, Any]]:
    """``chords_lv.json`` cells with ``t0`` become timed chord spans."""
    if not isinstance(document, dict):
        return []
    points: list[tuple[float, str]] = []
    for cell in document.get("cells") or []:
        if not isinstance(cell, dict) or "t0" not in cell:
            continue
        try:
            start = float(cell["t0"])
        except (TypeError, ValueError):
            continue
        name = str(cell.get("chord") or "")
        if start < 0 or not name:
            continue
        points.append((start, name))
    points.sort()
    chords: list[dict[str, Any]] = []
    for index, (start, name) in enumerate(points):
        end = points[index + 1][0] if index + 1 < len(points) else start + 0.5
        if end <= start:
            continue
        chords.append({"start": round(start, 4), "end": round(end, 4), "name": name})
    return chords


def from_song_analysis(
    foundation: dict[str, Any],
    *,
    sections: list[dict[str, Any]] | None = None,
    chords: dict[str, Any] | list[dict[str, Any]] | None = None,
    title: str = "",
    artist: str = "",
    source: str = "",
) -> dict[str, Any]:
    """Build a normalized analysis from a foundation document."""
    beats = foundation.get("beat_times") or foundation.get("beats") or []
    downbeats = foundation.get("downbeat_times") or foundation.get("downbeats") or []
    bpm = foundation.get("pulse_bpm")
    if bpm is None:
        bar_bpm = foundation.get("bar_bpm")
        if isinstance(bar_bpm, list) and bar_bpm:
            try:
                bpm = sorted(float(item) for item in bar_bpm)[len(bar_bpm) // 2]
            except (TypeError, ValueError):
                bpm = None
    key_top = foundation.get("key_top2") or []
    tonic, mode, _unused = ("", "", 0.0)
    key_confidence = 0.0
    if isinstance(key_top, list) and key_top:
        first = key_top[0]
        if isinstance(first, (list, tuple)) and first:
            tonic, mode, _unused = parse_key_label(str(first[0]))
            if len(first) > 1:
                try:
                    key_confidence = float(first[1])
                except (TypeError, ValueError):
                    key_confidence = 0.0
        elif isinstance(first, str):
            tonic, mode, _unused = parse_key_label(first)
    try:
        beats_per_bar = int(foundation.get("beats_per_bar") or 4)
    except (TypeError, ValueError):
        beats_per_bar = 4
    duration = foundation.get("music_end")
    if duration is None and beats:
        try:
            duration = float(list(beats)[-1])
        except (TypeError, ValueError):
            duration = 0.0
    chord_list: list[dict[str, Any]]
    if isinstance(chords, dict):
        chord_list = chords_from_cells(chords)
    elif isinstance(chords, list):
        chord_list = [item for item in chords if isinstance(item, dict)]
    else:
        chord_list = []
    partial = not sections
    confidence = 0.8 if beats else 0.2
    raw = {
        "version": 1,
        "partial": partial,
        "confidence": confidence,
        "recording": {
            "id": recording_id(
                title=title or str(foundation.get("audio") or ""),
                bpm=float(bpm) if bpm is not None else None,
                beats=[float(item) for item in beats] if beats else [],
            ),
            "title": title,
            "artist": artist,
            "duration": duration or 0.0,
            "source": source or str(foundation.get("audio") or ""),
        },
        "tempo": {"bpm": bpm, "confidence": 0.8 if bpm else 0.0},
        "meter": {"beats_per_bar": beats_per_bar, "confidence": 0.7 if downbeats else 0.3},
        "key": {"tonic": tonic, "mode": mode, "confidence": key_confidence},
        "beats": beats,
        "downbeats": downbeats,
        "sections": sections or [],
        "chords": chord_list,
        "sources": ["song-analysis:foundation"],
    }
    if chord_list:
        raw["sources"].append("song-analysis:chords")
    return normalize_analysis(raw)
