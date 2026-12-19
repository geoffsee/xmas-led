"""Install a compiled show onto the controller's arrangement and music state.

The HTTP handler and the MCP server both call these functions. They mutate
plain dicts the Art-Net loop already owns. They do not render frames.
"""

from __future__ import annotations

from typing import Any

from arrangement import resolve_clip
from music.clock import fresh_clock, public_clock, resolve_playhead
from music.compile import compile_analysis, validate_program
from music.contract import normalize_analysis
from music.events import accent_speed, normalize_events
from music.tempo import pulse_ratio

SYNC_LIMIT = 120.0


class MusicError(ValueError):
    """The show payload cannot be loaded. The caller should not apply it."""


def fresh_music() -> dict[str, Any]:
    return {
        "operating_mode": "off",
        "autonomous": False,
        "manual_hold": False,
        "suspended": False,
        "recording_id": "",
        "title": "",
        "artist": "",
        "bpm": None,
        "confidence": 0.0,
        "source_kind": "none",
        "source_label": "",
        "follow_path": "",
        "override_mode": None,
        "override_speed": None,
        "features": None,
        "votes": [],
        "error": "",
        "partial": False,
        "finished": False,
        "on_break": False,
        "aligned": False,
        "auto_show": True,
        "station_track": "",
        "station_show": False,
        "track_id": "",
        "station_elapsed": None,
        "prepared_id": "",
        "score_file": "",
        "meta_error": "",
        "key": {"tonic": "", "mode": "", "confidence": 0.0},
    }


def pause_transport(arr: dict[str, Any], now: float) -> None:
    """Freeze the playhead into ``offset`` and stop extrapolation."""
    if arr.get("playing"):
        playhead = resolve_playhead(arr, now)
    else:
        playhead = float(arr.get("offset") or 0.0)
    arr["offset"] = playhead
    arr["playing"] = False
    arr["t0"] = None
    clock = arr.setdefault("clock", fresh_clock())
    sync = float(clock.get("sync_offset") or 0.0)
    clock["position"] = playhead - sync
    clock["updated_at"] = None


def play_transport(arr: dict[str, Any], now: float) -> None:
    """Start playback from ``offset``. External clocks stamp that position now."""
    if not arr.get("clips"):
        return
    arr["playing"] = True
    arr["t0"] = now
    clock = arr.setdefault("clock", fresh_clock())
    if str(clock.get("source") or "internal") == "external":
        sync = float(clock.get("sync_offset") or 0.0)
        clock["position"] = float(arr.get("offset") or 0.0) - sync
        clock["updated_at"] = now


def stop_transport(arr: dict[str, Any]) -> None:
    arr["playing"] = False
    arr["t0"] = None
    arr["offset"] = 0.0
    clock = arr.setdefault("clock", fresh_clock())
    clock["position"] = 0.0
    clock["updated_at"] = None


def note_manual_control(music: dict[str, Any], arrangement: dict[str, Any], now: float) -> None:
    """Palette, blackout, or an explicit manual action wins over autonomy."""
    music["manual_hold"] = True
    music["autonomous"] = False
    music["operating_mode"] = "manual"
    music["override_mode"] = None
    music["override_speed"] = None
    music["suspended"] = False
    music["votes"] = []
    if arrangement.get("playing"):
        pause_transport(arrangement, now)


def seek_transport(arr: dict[str, Any], position: float, now: float) -> float:
    """Move the playhead to ``position`` seconds. Returns the clamped position."""
    length = 0.0
    clips = arr.get("clips") or []
    if clips:
        length = max(float(clip["start"]) + float(clip["duration"]) for clip in clips)
    target = max(0.0, float(position))
    if length > 0:
        target = min(target, length)
    clock = arr.setdefault("clock", fresh_clock())
    sync = float(clock.get("sync_offset") or 0.0)
    arr["offset"] = target
    clock["position"] = target - sync
    if arr.get("playing") and str(clock.get("source") or "") == "external":
        clock["updated_at"] = now
    elif not arr.get("playing"):
        clock["updated_at"] = None
    return target


def set_sync_offset(arr: dict[str, Any], seconds: float, now: float) -> float:
    """Set the absolute sync offset, keeping the current playhead stable."""
    offset = max(-SYNC_LIMIT, min(SYNC_LIMIT, float(seconds)))
    clock = arr.setdefault("clock", fresh_clock())
    playhead = resolve_playhead(arr, now) if arr.get("playing") else float(arr.get("offset") or 0.0)
    clock["sync_offset"] = offset
    # position + sync == playhead, so changing sync rewinds the stored position.
    clock["position"] = playhead - offset
    if arr.get("playing") and str(clock.get("source") or "") == "external":
        clock["updated_at"] = now
    return offset


def _show_dict(payload: dict[str, Any]) -> dict[str, Any]:
    show = payload.get("show")
    if isinstance(show, dict):
        return show
    return payload


def prepare_activation(
    payload: dict[str, Any],
    allowed_modes: set[str] | frozenset[str] | tuple[str, ...],
) -> dict[str, Any]:
    """Validate and normalize a show. Raises ``MusicError`` before any mutation."""
    show = _show_dict(payload)
    analysis = show.get("analysis")
    if analysis is not None and not show.get("clips"):
        if not isinstance(analysis, dict):
            raise MusicError("analysis must be an object")
        compiled = compile_analysis(normalize_analysis(analysis), allowed_modes=allowed_modes)
    else:
        compiled = {
            "clips": show.get("clips") or [],
            "events": show.get("events") or [],
            "notes": list(show.get("notes") or []),
            "sections": show.get("sections") or [],
            "recording_id": show.get("recording_id") or "",
            "title": show.get("title") or "",
            "artist": show.get("artist") or "",
            "bpm": show.get("bpm"),
            "confidence": show.get("confidence") or 0.0,
            "partial": bool(show.get("partial")),
            "key": show.get("key") or {},
            "audio_path": show.get("audio_path") or "",
            "compiler": show.get("compiler") or "",
        }
        if isinstance(analysis, dict):
            normalized = normalize_analysis(analysis)
            compiled["recording_id"] = compiled["recording_id"] or normalized["recording"]["id"]
            compiled["title"] = compiled["title"] or normalized["recording"]["title"]
            compiled["artist"] = compiled["artist"] or normalized["recording"]["artist"]
            compiled["bpm"] = (
                compiled["bpm"] if compiled["bpm"] is not None else normalized["tempo"]["bpm"]
            )
            compiled["audio_path"] = compiled["audio_path"] or normalized["recording"]["source"]
    errors = validate_program(compiled["clips"], compiled["events"], allowed_modes=allowed_modes)
    if errors:
        raise MusicError("; ".join(errors))
    if not compiled["clips"]:
        raise MusicError("the show has no clips")
    try:
        position = float(payload.get("position", show.get("position", 0.0)) or 0.0)
    except (TypeError, ValueError) as exc:
        raise MusicError("position must be a number") from exc
    compiled["position"] = max(0.0, position)
    compiled["loop"] = bool(payload.get("loop", show.get("loop", False)))
    return compiled


def activate_show(
    arrangement: dict[str, Any],
    music: dict[str, Any],
    payload: dict[str, Any],
    now: float,
    allowed_modes: set[str] | frozenset[str] | tuple[str, ...],
) -> dict[str, Any]:
    """Replace the timeline with a prepared show and start the external clock."""
    compiled = prepare_activation(payload, allowed_modes)
    arrangement["clips"] = compiled["clips"]
    arrangement["events"] = normalize_events(compiled["events"])
    arrangement["notes"] = list(compiled.get("notes") or [])
    arrangement["sections"] = list(compiled["sections"])
    arrangement["loop"] = compiled["loop"]
    clock = arrangement.setdefault("clock", fresh_clock())
    clock["source"] = "external"
    clock["rate"] = 1.0
    clock["confidence"] = float(compiled.get("confidence") or 0.0) or 1.0
    clock["follow"] = "free"
    clock["sync_offset"] = float(clock.get("sync_offset") or 0.0)
    audio_path = str(compiled.get("audio_path") or "")
    music.update(
        {
            "operating_mode": "choreographed",
            "autonomous": True,
            "manual_hold": False,
            "suspended": False,
            "recording_id": str(compiled.get("recording_id") or ""),
            "title": str(compiled.get("title") or ""),
            "artist": str(compiled.get("artist") or ""),
            "bpm": compiled.get("bpm"),
            "confidence": clock["confidence"],
            "follow_path": audio_path,
            "override_mode": None,
            "override_speed": None,
            "votes": ["choreographed", "choreographed", "choreographed"],
            "error": "",
            "partial": bool(compiled.get("partial")),
            "finished": False,
            "on_break": False,
            "key": compiled.get("key") or {},
        }
    )
    arrangement["offset"] = 0.0
    arrangement["playing"] = False
    seek_transport(arrangement, compiled["position"], now)
    play_transport(arrangement, now)
    return compiled


def apply_music_action(
    arrangement: dict[str, Any],
    music: dict[str, Any],
    payload: dict[str, Any],
    now: float,
    allowed_modes: set[str] | frozenset[str] | tuple[str, ...],
) -> None:
    """Apply one ``music`` object from ``POST /api/state``. Raises ``MusicError``."""
    action = str(payload.get("action") or "")
    if action == "activate":
        activate_show(arrangement, music, payload, now, allowed_modes)
        music["station_show"] = False
        return
    if action == "seek":
        try:
            position = float(payload["position"])
        except (KeyError, TypeError, ValueError) as exc:
            raise MusicError("seek requires position") from exc
        seek_transport(arrangement, position, now)
        music["seek_request"] = arrangement["offset"]
        music["finished"] = False
        return
    if action == "manual":
        note_manual_control(music, arrangement, now)
        return
    if action == "release":
        music["manual_hold"] = False
        if music.get("recording_id") and arrangement.get("clips"):
            music["autonomous"] = True
            music["operating_mode"] = "choreographed"
            music["votes"] = ["choreographed", "choreographed", "choreographed"]
            music["suspended"] = False
            music["override_mode"] = None
            clock = arrangement.setdefault("clock", fresh_clock())
            clock["source"] = "external"
            if music.get("finished"):
                music["finished"] = False
                arrangement["offset"] = 0.0
            play_transport(arrangement, now)
        elif music.get("source_kind") not in ("", "none"):
            music["autonomous"] = True
            music["operating_mode"] = "reactive"
            music["votes"] = []
        else:
            music["autonomous"] = False
            music["operating_mode"] = "off"
            music["override_mode"] = None
        return
    if action == "set_mode":
        mode = str(payload.get("mode") or "")
        if mode not in ("off", "choreographed", "reactive", "ambient", "manual"):
            raise MusicError("unknown music mode")
        if mode == "manual":
            note_manual_control(music, arrangement, now)
            return
        if mode == "off":
            note_manual_control(music, arrangement, now)
            music["operating_mode"] = "off"
            music["manual_hold"] = False
            return
        if mode == "choreographed" and not arrangement.get("clips"):
            raise MusicError("load a show before choreographed mode")
        music["manual_hold"] = False
        music["autonomous"] = True
        music["operating_mode"] = mode
        music["votes"] = [mode, mode, mode]
        if mode == "choreographed":
            music["auto_show"] = True
            clock = arrangement.setdefault("clock", fresh_clock())
            clock["source"] = "external"
            music["override_mode"] = None
            play_transport(arrangement, now)
        else:
            music["auto_show"] = False
            music["station_show"] = False
            if arrangement.get("playing"):
                pause_transport(arrangement, now)
            music["suspended"] = True
        return
    if action == "set_offset":
        try:
            seconds = float(payload["seconds"])
        except (KeyError, TypeError, ValueError) as exc:
            raise MusicError("set_offset requires seconds") from exc
        if (
            music.get("station_show")
            and arrangement.get("playing")
            and not music.get("manual_hold")
        ):
            # Keep the station timestamp intact so the requested shift takes
            # effect immediately, independently of automatic drift correction.
            arrangement["clock"]["sync_offset"] = max(-SYNC_LIMIT, min(SYNC_LIMIT, seconds))
        else:
            set_sync_offset(arrangement, seconds, now)
        return
    if action == "set_source":
        kind = str(payload.get("kind") or "none")
        if kind not in ("none", "file", "stream", "fm"):
            raise MusicError("source kind must be none, file, stream, or fm")
        music["source_kind"] = kind
        music["source_label"] = str(payload.get("label") or payload.get("url") or "")
        music["aligned"] = False
        if kind == "stream":
            music["confidence"] = 0.0
            music["manual_hold"] = False
            music["autonomous"] = True
            music["operating_mode"] = "reactive"
            music["votes"] = []
            music["finished"] = False
            music["auto_show"] = True
        elif kind == "none":
            music["autonomous"] = False
            music["operating_mode"] = "off"
        return
    if action == "listen":
        from music.source import BREEZE

        music["source_kind"] = "stream"
        music["source_label"] = str(payload.get("url") or BREEZE["stream"])
        music["aligned"] = False
        music["confidence"] = 0.0
        music["manual_hold"] = False
        music["autonomous"] = True
        music["operating_mode"] = "reactive"
        music["votes"] = []
        music["finished"] = False
        music["suspended"] = True
        music["auto_show"] = True
        return
    if action == "set_features":
        features = payload.get("features")
        if features is not None and not isinstance(features, dict):
            raise MusicError("features must be an object")
        music["features"] = features
        return
    if action == "":
        return
    raise MusicError(f"unknown music action: {action}")


def ports_for_frame(
    *,
    manual_mode: str,
    base_speed: float,
    playhead: float,
    playing: bool,
    loop: bool,
    clips: list[dict[str, Any]],
    events: list[dict[str, Any]],
    clock_source: str,
    override_mode: str | None,
    override_speed: float | None,
    chart_bpm: float | None = None,
    heard_bpm: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Per-port mode, speed, tint, and optional musical effect time.

    ``effect_time`` is None for the legacy process clock. A float means the
    effect should render as a function of that musical position.
    """
    synced = playing and clock_source == "external" and not override_mode
    effect_time = playhead if synced else None
    plans: dict[str, dict[str, Any]] = {}
    for port in ("1", "2"):
        mode = manual_mode
        speed = base_speed
        color = None
        if override_mode:
            mode = override_mode
            if override_speed is not None:
                speed = float(override_speed)
        elif playing:
            clip = resolve_clip(clips, playhead, loop=loop, port=port)
            if clip is not None:
                mode = str(clip["mode"])
                if "speed" in clip:
                    speed = base_speed * float(clip["speed"])
                if clip.get("color"):
                    color = tuple(int(channel) for channel in clip["color"])
            speed *= accent_speed(events, playhead, port)
            speed *= pulse_ratio(chart_bpm, heard_bpm)
        speed = min(3.0, max(0.15, float(speed)))
        plans[port] = {
            "mode": mode,
            "speed": speed,
            "color": color,
            "effect_time": effect_time,
        }
    return plans


def public_music(music: dict[str, Any], arrangement: dict[str, Any], now: float) -> dict[str, Any]:
    features = music.get("features") if isinstance(music.get("features"), dict) else None
    public_features = None
    if features:
        public_features = {
            "rms": features.get("rms"),
            "onset": features.get("onset"),
            "bpm": features.get("bpm"),
            "bpm_confidence": features.get("bpm_confidence"),
            "speech": bool(features.get("speech")),
            "silence": bool(features.get("silence")),
        }
    return {
        "operating_mode": music.get("operating_mode") or "off",
        "autonomous": bool(music.get("autonomous")),
        "manual_hold": bool(music.get("manual_hold")),
        "recording_id": music.get("recording_id") or "",
        "title": music.get("title") or "",
        "artist": music.get("artist") or "",
        "bpm": music.get("bpm"),
        "confidence": music.get("confidence") or 0.0,
        "source_kind": music.get("source_kind") or "none",
        "source_label": music.get("source_label") or "",
        "track_id": music.get("track_id") or "",
        "station_elapsed": music.get("station_elapsed"),
        "fm_timing": music.get("fm_timing"),
        "prepared_id": music.get("prepared_id") or "",
        "score_file": music.get("score_file") or "",
        "on_break": bool(music.get("on_break")),
        "meta_error": music.get("meta_error") or "",
        "override_mode": music.get("override_mode"),
        "partial": bool(music.get("partial")),
        "key": music.get("key") or {},
        "error": music.get("error") or "",
        "features": public_features,
        "clock": public_clock(arrangement, now),
    }


def saved_clock_fields(arr: dict[str, Any], raw: dict[str, Any], now: float) -> None:
    """Load optional events, sections, and clock from a config arrangement."""
    arr["events"] = normalize_events(raw.get("events"))
    sections = raw.get("sections")
    cleaned: list[dict[str, Any]] = []
    if isinstance(sections, list):
        for item in sections:
            if not isinstance(item, dict):
                continue
            try:
                start = float(item["start"])
                end = float(item["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if end <= start or start < 0:
                continue
            cleaned.append(
                {
                    "start": round(start, 4),
                    "end": round(end, 4),
                    "label": str(item.get("label") or "section"),
                    "role": str(item.get("role") or ""),
                }
            )
    arr["sections"] = cleaned
    clock = arr.setdefault("clock", fresh_clock())
    saved = raw.get("clock") if isinstance(raw.get("clock"), dict) else {}
    source = str(saved.get("source") or "internal")
    clock["source"] = source if source in ("internal", "external") else "internal"
    try:
        clock["rate"] = min(2.0, max(0.0, float(saved.get("rate", 1.0))))
    except (TypeError, ValueError):
        clock["rate"] = 1.0
    try:
        clock["sync_offset"] = max(
            -SYNC_LIMIT, min(SYNC_LIMIT, float(saved.get("sync_offset", 0.0)))
        )
    except (TypeError, ValueError):
        clock["sync_offset"] = 0.0
    follow = str(saved.get("follow") or "free")
    clock["follow"] = follow if follow in ("free", "measured") else "free"
    try:
        clock["confidence"] = min(1.0, max(0.0, float(saved.get("confidence", 1.0))))
    except (TypeError, ValueError):
        clock["confidence"] = 1.0
    if arr.get("playing") and clock["source"] == "external":
        clock["position"] = float(arr.get("offset") or 0.0) - float(clock["sync_offset"])
        clock["updated_at"] = now
    else:
        clock["position"] = float(arr.get("offset") or 0.0)
        clock["updated_at"] = None
