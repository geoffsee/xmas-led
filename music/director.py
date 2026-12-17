"""Operating-mode state machine for autonomous shows.

Choreographed, reactive, and ambient are the three music modes. Manual hold
and a stopped autonomous flag leave the lighting state alone. Transitions
require three matching observations so a single bad confidence sample does
not change the room.
"""

from __future__ import annotations

from typing import Any

from music.show import pause_transport, play_transport

CONFIDENCE_SHOW = 0.62
VOTES = 3


def classify(features: dict[str, Any] | None, *, has_show: bool, confidence: float) -> str:
    """One observation, before hysteresis."""
    if has_show and confidence >= CONFIDENCE_SHOW:
        return "choreographed"
    if features and (features.get("silence") or features.get("speech")):
        return "ambient"
    rms = 0.0
    if features:
        try:
            rms = float(features.get("rms") or 0.0)
        except (TypeError, ValueError):
            rms = 0.0
    if features and rms >= 0.05:
        return "reactive"
    return "ambient"


def effect_for(mode: str, features: dict[str, Any] | None) -> str:
    """Fallback when no show clip is on the playhead.

    These modes draw their own red and white. Twinkle, aurora, and candle
    follow the port tint, so a white picker lights both canes the same way.
    """
    if mode == "ambient":
        return "candycane"
    onset = 0.0
    rms = 0.0
    if features:
        try:
            onset = float(features.get("onset") or 0.0)
            rms = float(features.get("rms") or 0.0)
        except (TypeError, ValueError):
            onset = 0.0
            rms = 0.0
    if rms >= 0.2 and (onset >= 0.8 or rms >= 0.45):
        return "counterrotate"
    return "candycane"


def speed_for(mode: str, features: dict[str, Any] | None) -> float:
    bpm = None if not features else features.get("bpm")
    try:
        bpm_value = float(bpm) if bpm is not None else 0.0
    except (TypeError, ValueError):
        bpm_value = 0.0
    if bpm_value <= 0:
        return 0.6 if mode == "ambient" else 0.9
    return min(1.6, max(0.4, bpm_value / 120.0))


def _confidence(music: dict[str, Any], arrangement: dict[str, Any], now: float) -> float:
    clock = arrangement.get("clock") if isinstance(arrangement.get("clock"), dict) else {}
    try:
        confidence = float(clock.get("confidence") if clock else music.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    updated = clock.get("updated_at")
    if str(clock.get("follow") or "") == "measured" and updated is not None:
        age = float(now) - float(updated)
        hold = float(clock.get("hold_s") or 8.0)
        if age > hold:
            confidence = 0.0
            clock["confidence"] = 0.0
    return confidence


def _adopt_measured(arrangement: dict[str, Any], now: float) -> None:
    clock = arrangement.setdefault("clock", {})
    sync = float(clock.get("sync_offset") or 0.0)
    measured = float(clock.get("position") or 0.0) + sync
    updated = clock.get("updated_at")
    if updated is not None:
        rate = min(2.0, max(0.0, float(clock.get("rate") or 1.0)))
        elapsed = max(0.0, float(now) - float(updated)) * rate
        if str(clock.get("follow") or "") == "measured":
            elapsed = min(elapsed, float(clock.get("hold_s") or 8.0))
        measured += elapsed
    arrangement["offset"] = max(0.0, measured)


def tick_supervisor(music: dict[str, Any], arrangement: dict[str, Any], now: float) -> None:
    """Advance the mode machine. Caller holds the state lock."""
    if not music.get("autonomous") or music.get("manual_hold"):
        music["override_mode"] = None
        return
    if music.get("on_break") or (music.get("finished") and music.get("station_show")):
        # The listed song is over. Hold a slow cane instead of the last chorus
        # until the next title arrives. Speech inside a song does not set this.
        music["on_break"] = True
        music["finished"] = True
        music["operating_mode"] = "choreographed"
        music["override_mode"] = "candycane"
        music["override_speed"] = 0.4
        if arrangement.get("playing"):
            pause_transport(arrangement, now)
        return
    if music.get("station_show") and arrangement.get("clips"):
        # The station clock is the alignment. Stream speech and a short
        # template must not replace the chart with a tinted throb.
        music["operating_mode"] = "choreographed"
        music["override_mode"] = None
        music["override_speed"] = None
        music["votes"] = ["choreographed", "choreographed", "choreographed"]
        if music.get("suspended") and not arrangement.get("playing"):
            play_transport(arrangement, now)
            music["suspended"] = False
        return
    if music.get("finished"):
        music["operating_mode"] = "ambient"
        music["override_mode"] = music.get("override_mode") or "candycane"
        music["override_speed"] = (
            music.get("override_speed") if music.get("override_speed") is not None else 0.6
        )
        return
    features = music.get("features") if isinstance(music.get("features"), dict) else None
    has_show = bool(music.get("recording_id")) and bool(arrangement.get("clips"))
    label = classify(
        features,
        has_show=has_show,
        confidence=_confidence(music, arrangement, now),
    )
    votes: list[str] = music.setdefault("votes", [])
    votes.append(label)
    del votes[:-VOTES]
    if len(votes) < VOTES or any(vote != label for vote in votes):
        return
    music["operating_mode"] = label
    clock = arrangement.get("clock") if isinstance(arrangement.get("clock"), dict) else {}
    if label == "choreographed":
        music["override_mode"] = None
        music["override_speed"] = None
        if music.get("suspended"):
            _adopt_measured(arrangement, now)
            play_transport(arrangement, now)
            music["suspended"] = False
        return
    if arrangement.get("playing") and str(clock.get("source") or "") == "external":
        pause_transport(arrangement, now)
        music["suspended"] = True
    music["override_mode"] = effect_for(label, features)
    music["override_speed"] = speed_for(label, features)
