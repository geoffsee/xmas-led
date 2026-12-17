"""Versioned, hardware-independent musical analysis document.

Partial documents are valid. Missing lists stay empty and ``partial`` is true
when section structure was not supplied by an upstream analyzer.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

from music import ANALYSIS_VERSION

ROLES = ("chorus", "verse", "build", "break", "intro", "outro", "phrase")


def empty_analysis() -> dict[str, Any]:
    return {
        "version": ANALYSIS_VERSION,
        "partial": True,
        "confidence": 0.0,
        "recording": {
            "id": "",
            "title": "",
            "artist": "",
            "duration": 0.0,
            "source": "",
        },
        "tempo": {"bpm": None, "confidence": 0.0},
        "meter": {"beats_per_bar": 4, "confidence": 0.0},
        "key": {"tonic": "", "mode": "", "confidence": 0.0},
        "beats": [],
        "downbeats": [],
        "sections": [],
        "chords": [],
        "drums": [],
        "bass": [],
        "vocals": [],
        "loudness": {"rms": None},
        "sources": [],
    }


def recording_id(
    *, title: str = "", bpm: float | None = None, beats: list[float] | None = None
) -> str:
    """Stable id from the timing grid. The same recording analyzes to the same id."""
    head = ",".join(f"{float(beat):.3f}" for beat in (beats or [])[:64])
    payload = f"{title}|{'' if bpm is None else round(float(bpm), 2)}|{head}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _times(value: Any) -> list[float]:
    if not isinstance(value, list):
        return []
    times: list[float] = []
    for item in value:
        number = _number(item)
        if number is None or number < 0:
            continue
        times.append(round(number, 4))
    times.sort()
    return times


def _role(label: str, explicit: str) -> str:
    if explicit in ROLES:
        return explicit
    text = label.lower()
    order = (
        ("pre-chorus", "build"),
        ("prechorus", "build"),
        ("chorus", "chorus"),
        ("hook", "chorus"),
        ("refrain", "chorus"),
        ("drop", "chorus"),
        ("build", "build"),
        ("rise", "build"),
        ("breakdown", "break"),
        ("break", "break"),
        ("bridge", "break"),
        ("intro", "intro"),
        ("outro", "outro"),
        ("verse", "verse"),
        ("speech", "break"),
        ("commercial", "break"),
    )
    for needle, role in order:
        if needle in text:
            return role
    return "phrase"


def normalize_analysis(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Coerce an untrusted document into the version 1 shape."""
    doc = empty_analysis()
    if not isinstance(raw, dict):
        return doc
    recording = raw.get("recording") if isinstance(raw.get("recording"), dict) else {}
    title = str(recording.get("title") or "")
    artist = str(recording.get("artist") or "")
    source = str(recording.get("source") or "")
    duration = _number(recording.get("duration")) or 0.0
    doc["recording"] = {
        "id": str(recording.get("id") or ""),
        "title": title,
        "artist": artist,
        "duration": max(0.0, duration),
        "source": source,
    }
    tempo = raw.get("tempo") if isinstance(raw.get("tempo"), dict) else {}
    bpm = _number(tempo.get("bpm"))
    if bpm is not None and bpm <= 0:
        bpm = None
    tempo_confidence = _number(tempo.get("confidence")) or 0.0
    doc["tempo"] = {
        "bpm": None if bpm is None else round(bpm, 3),
        "confidence": min(1.0, max(0.0, tempo_confidence)),
    }
    meter = raw.get("meter") if isinstance(raw.get("meter"), dict) else {}
    beats_per_bar = _number(meter.get("beats_per_bar")) or 4
    doc["meter"] = {
        "beats_per_bar": max(1, min(16, int(beats_per_bar))),
        "confidence": min(1.0, max(0.0, _number(meter.get("confidence")) or 0.0)),
    }
    key = raw.get("key") if isinstance(raw.get("key"), dict) else {}
    mode = str(key.get("mode") or "").lower()
    if mode not in ("major", "minor", ""):
        mode = ""
    doc["key"] = {
        "tonic": str(key.get("tonic") or ""),
        "mode": mode,
        "confidence": min(1.0, max(0.0, _number(key.get("confidence")) or 0.0)),
    }
    doc["beats"] = _times(raw.get("beats"))
    doc["downbeats"] = _times(raw.get("downbeats"))
    sections: list[dict[str, Any]] = []
    raw_sections = raw.get("sections")
    if isinstance(raw_sections, list):
        for item in raw_sections:
            if not isinstance(item, dict):
                continue
            start = _number(item.get("start"))
            end = _number(item.get("end"))
            if start is None or end is None or end <= start or start < 0:
                continue
            label = str(item.get("label") or "section")
            energy = _number(item.get("energy"))
            section: dict[str, Any] = {
                "start": round(start, 4),
                "end": round(end, 4),
                "label": label,
                "role": _role(label, str(item.get("role") or "")),
            }
            if energy is not None:
                section["energy"] = min(1.0, max(0.0, energy))
            sections.append(section)
    sections.sort(key=lambda section: (section["start"], section["end"]))
    doc["sections"] = sections
    for name in ("chords", "drums", "bass", "vocals"):
        items = raw.get(name)
        if not isinstance(items, list):
            continue
        cleaned: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            start = _number(item.get("start"))
            if start is None or start < 0:
                continue
            entry = {"start": round(start, 4)}
            end = _number(item.get("end"))
            if end is not None and end > start:
                entry["end"] = round(end, 4)
            if item.get("name"):
                entry["name"] = str(item["name"])
            if item.get("label"):
                entry["label"] = str(item["label"])
            cleaned.append(entry)
        doc[name] = cleaned
    loudness = raw.get("loudness") if isinstance(raw.get("loudness"), dict) else {}
    rms = _number(loudness.get("rms"))
    doc["loudness"] = {"rms": None if rms is None else round(rms, 4)}
    sources = raw.get("sources")
    if isinstance(sources, list):
        doc["sources"] = [str(item) for item in sources if item]
    overall = _number(raw.get("confidence"))
    if overall is None:
        overall = doc["tempo"]["confidence"]
    doc["confidence"] = min(1.0, max(0.0, overall))
    supplied_partial = raw.get("partial")
    doc["partial"] = True if supplied_partial is None else bool(supplied_partial)
    if not doc["sections"]:
        doc["partial"] = True
    if not doc["recording"]["id"]:
        doc["recording"]["id"] = recording_id(
            title=title,
            bpm=doc["tempo"]["bpm"],
            beats=doc["beats"],
        )
    if doc["recording"]["duration"] <= 0:
        candidates = [doc["beats"][-1] if doc["beats"] else 0.0]
        if doc["sections"]:
            candidates.append(doc["sections"][-1]["end"])
        doc["recording"]["duration"] = round(max(candidates), 4)
    return doc
