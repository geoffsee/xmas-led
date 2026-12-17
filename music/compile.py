"""Compile a musical analysis into a two-lane arrangement.

Section clips use modes that already exist. A matched score puts its melody,
bass, and drums on ``notes`` and punches accents on those hits. A chart with
no notes still punches chorus downbeats. Existing arrangements without events
or clip speed keep working: those fields are optional.
"""

from __future__ import annotations

from typing import Any

from arrangement import normalize_clips
from effects import MODES
from music import COMPILER_VERSION
from music.contract import normalize_analysis
from music.events import normalize_events, validate_events
from music.suitability import ROLE_MODES, ROLE_SPEED, colors_for, modes_for

COLOR_CAP = 200
MAJOR = ((196, 36, 32), (200, 150, 48))
MINOR = ((18, 96, 70), (64, 104, 168))
NEUTRAL = ((180, 40, 28), (20, 90, 55))
_NOTE_KINDS = frozenset({"melody", "bass", "kick", "snare"})


def _palette(analysis: dict[str, Any]) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    mode = str((analysis.get("key") or {}).get("mode") or "")
    if mode == "minor":
        return MINOR
    if mode == "major":
        return MAJOR
    return NEUTRAL


def _song_seed(analysis: dict[str, Any]) -> int:
    """Different songs enter the effect pools at different points."""
    recording = analysis.get("recording") if isinstance(analysis.get("recording"), dict) else {}
    text = f"{recording.get('artist') or ''}|{recording.get('title') or ''}"
    total = 0
    for byte in text.encode():
        total = (total * 33 + byte) % 997
    return total


def _cap(color: tuple[int, int, int]) -> list[int]:
    return [max(0, min(COLOR_CAP, channel)) for channel in color]


def _downbeats(analysis: dict[str, Any]) -> list[float]:
    if analysis.get("downbeats"):
        return [float(item) for item in analysis["downbeats"]]
    beats = [float(item) for item in analysis.get("beats") or []]
    step = int((analysis.get("meter") or {}).get("beats_per_bar") or 4)
    return beats[:: max(1, step)]


def _coalesce(sections: list[dict[str, Any]], duration: float) -> list[dict[str, Any]]:
    """Fill gaps, then fold anything under a second into its neighbor."""
    if duration <= 0:
        return []
    ordered = sorted(sections, key=lambda section: float(section["start"]))
    filled: list[dict[str, Any]] = []
    cursor = 0.0
    for section in ordered:
        start = max(0.0, float(section["start"]))
        end = min(duration, float(section["end"]))
        if end <= start:
            continue
        if start > cursor + 0.05:
            filled.append(
                {"start": cursor, "end": start, "label": "Phrase", "role": "phrase"}
            )
        filled.append(
            {
                "start": start,
                "end": end,
                "label": str(section.get("label") or section.get("role") or "Phrase"),
                "role": str(section.get("role") or "phrase"),
                "energy": section.get("energy"),
            }
        )
        cursor = end
    if duration - cursor > 0.05:
        filled.append(
            {"start": cursor, "end": duration, "label": "Phrase", "role": "phrase"}
        )
    if not filled:
        filled.append({"start": 0.0, "end": duration, "label": "Phrase", "role": "phrase"})
    merged: list[dict[str, Any]] = [dict(filled[0])]
    for section in filled[1:]:
        span = float(section["end"]) - float(section["start"])
        if span < 1.0:
            merged[-1]["end"] = section["end"]
        else:
            merged.append(dict(section))
    if len(merged) > 1 and float(merged[0]["end"]) - float(merged[0]["start"]) < 1.0:
        merged[1]["start"] = merged[0]["start"]
        merged.pop(0)
    # A single short recording still needs a clip the server will keep.
    if len(merged) == 1 and float(merged[0]["end"]) - float(merged[0]["start"]) < 1.0:
        merged[0]["end"] = float(merged[0]["start"]) + 1.0
    for section in merged:
        section["start"] = round(float(section["start"]), 4)
        section["end"] = round(float(section["end"]), 4)
        if section["role"] not in ROLE_MODES:
            section["role"] = "phrase"
    return merged


def compile_analysis(
    raw: dict[str, Any],
    *,
    allowed_modes: set[str] | frozenset[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Return clips, accents, and sections ready for ``/api/state``."""
    analysis = normalize_analysis(raw)
    allowed = set(allowed_modes or MODES)
    duration = float(analysis["recording"]["duration"] or 0.0)
    sections = _coalesce(list(analysis["sections"]), duration)
    if sections:
        duration = max(duration, float(sections[-1]["end"]))
    bpm = analysis["tempo"]["bpm"]
    tempo_scale = 1.0
    if isinstance(bpm, (int, float)) and bpm > 0:
        tempo_scale = min(1.35, max(0.75, float(bpm) / 112.0))
    palette = _palette(analysis)
    roles = {section["role"] for section in sections}
    accent_roles = {"chorus"} if "chorus" in roles else {"build", "verse", "phrase"}
    clips: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    public_sections: list[dict[str, Any]] = []
    notes = _performance(raw.get("notes") if isinstance(raw, dict) else None)
    downbeats = _downbeats(analysis)
    accent_index = 0
    seen: dict[str, int] = {}
    seed = _song_seed(analysis)
    for index, section in enumerate(sections):
        role = section["role"]
        occurrence = seen.get(role, 0)
        seen[role] = occurrence + 1
        modes = modes_for(role, occurrence, seed, allowed)
        speed = round(min(1.8, max(0.35, ROLE_SPEED[role] * tempo_scale)), 4)
        start = float(section["start"])
        end = float(section["end"])
        public_sections.append(
            {
                "start": start,
                "end": end,
                "label": section["label"],
                "role": role,
            }
        )
        lane_colors = colors_for(role, occurrence + seed)
        for port, mode, tint in (
            ("1", modes[0], lane_colors[0]),
            ("2", modes[1], lane_colors[1]),
        ):
            color = _cap(tint if sum(tint) > 0 else (palette[0] if port == "1" else palette[1]))
            clips.append(
                {
                    "id": f"s{index}-p{port}",
                    "mode": mode,
                    "port": port,
                    "start": start,
                    "duration": round(end - start, 4),
                    "speed": speed,
                    "color": color,
                }
            )
        if role not in accent_roles:
            continue
        hits = [hit for hit in downbeats if start <= hit < end - 0.05]
        if role != "chorus":
            hits = hits[::2]
        for hit in hits:
            accent_index += 1
            events.append(
                {
                    "id": f"a{accent_index}",
                    "kind": "accent",
                    "port": "both",
                    "start": round(hit, 4),
                    "duration": 0.1 if role == "chorus" else 0.12,
                    "speed": 1.55 if role == "chorus" else 1.25,
                }
            )
    if notes:
        scored = _score_accents(notes)
        if scored:
            events = scored
    normalized_clips = normalize_clips(clips, allowed_modes=allowed)
    normalized_events = normalize_events(events)
    return {
        "version": 1,
        "compiler": COMPILER_VERSION,
        "recording_id": analysis["recording"]["id"],
        "title": analysis["recording"]["title"],
        "artist": analysis["recording"]["artist"],
        "bpm": bpm,
        "duration": round(duration, 4),
        "confidence": analysis["confidence"],
        "partial": analysis["partial"],
        "key": analysis["key"],
        "clips": normalized_clips,
        "events": normalized_events,
        "sections": public_sections,
        "notes": notes,
        "audio_path": analysis["recording"]["source"],
    }


def _performance(raw: Any) -> list[dict[str, Any]]:
    """Keep only notes the painter understands."""
    if not isinstance(raw, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        if kind not in _NOTE_KINDS:
            continue
        try:
            start = float(item["t"])
            duration = float(item.get("d", 0.12))
            pos = float(item.get("pos", 0.0))
            velocity = float(item.get("v", 0.7))
        except (KeyError, TypeError, ValueError):
            continue
        if start < 0 or duration <= 0:
            continue
        cleaned.append(
            {
                "t": round(start, 4),
                "d": round(min(0.6, max(0.04, duration)), 4),
                "kind": kind,
                "pos": round(min(1.0, max(0.0, pos)), 4),
                "v": round(min(1.0, max(0.0, velocity)), 4),
            }
        )
    cleaned.sort(key=lambda note: (note["t"], note["kind"]))
    return cleaned[:1200]


def _score_accents(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Speed punches on drum hits, or on high melody notes when the score has no drums."""
    hits = [note for note in notes if note["kind"] in {"kick", "snare"}]
    if not hits:
        hits = [
            note
            for note in notes
            if note["kind"] == "melody" and note["pos"] >= 0.62 and note["v"] >= 0.5
        ]
    events: list[dict[str, Any]] = []
    last = -1.0
    for note in hits:
        if note["t"] - last < 0.18:
            continue
        last = note["t"]
        speed = 1.2 + 0.5 * note["v"]
        if note["kind"] == "snare":
            speed += 0.15
        events.append(
            {
                "id": f"n{len(events) + 1}",
                "kind": "accent",
                "port": "both",
                "start": round(note["t"], 4),
                "duration": 0.09 if note["kind"] == "snare" else 0.12,
                "speed": round(min(2.0, speed), 4),
            }
        )
    return events


def validate_program(
    clips: list[Any],
    events: list[Any] | None,
    *,
    allowed_modes: set[str] | frozenset[str] | tuple[str, ...] | None = None,
) -> list[str]:
    """Return human-readable problems. An empty list means the show can load."""
    allowed = set(allowed_modes or MODES)
    errors: list[str] = []
    incoming = [clip for clip in clips if isinstance(clip, dict)]
    normalized = normalize_clips(incoming, allowed_modes=allowed)
    if len(normalized) != len(incoming):
        errors.append("a clip was dropped: unknown mode, overlap, or shorter than 1s")
    for clip in normalized:
        if clip["mode"] == "alternate":
            errors.append("alternate is reserved for manual identification, not a music show")
    errors.extend(validate_events(normalize_events(events)))
    return errors
