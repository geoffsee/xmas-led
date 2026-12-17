"""Now-playing lookup for 105.3 The Breeze.

``currentTrackMeta`` is empty for station 4900. The track-history feed is the
working source: the first row is the song the station says is on the air.
``startTime`` is the station's wall clock, so the elapsed value is a hint for
the display. It is not a recording alignment.
"""

from __future__ import annotations

import json
import time
import urllib.request
from typing import Any

TRACK_HISTORY = "https://api.iheart.com/api/v3/live-meta/stream/4900/trackHistory"


def parse_history(payload: dict[str, Any], *, now: float | None = None) -> dict[str, Any] | None:
    rows = payload.get("data")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    title = str(row.get("title") or "").strip()
    artist = str(row.get("artist") or "").strip()
    if not title and not artist:
        return None
    started = row.get("startTime")
    elapsed = None
    try:
        if started is not None and now is not None:
            elapsed = max(0.0, float(now) - float(started))
    except (TypeError, ValueError):
        elapsed = None
    duration = row.get("trackDuration")
    try:
        duration_s = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration_s = None
    return {
        "title": title,
        "artist": artist,
        "track_id": str(row.get("trackId") or ""),
        "album": str(row.get("album") or ""),
        "elapsed": None if elapsed is None else round(elapsed, 1),
        "duration": duration_s,
    }


def fetch_current(url: str = TRACK_HISTORY, *, timeout: float = 8.0) -> dict[str, Any] | None:
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "xmas-led"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        return None
    return parse_history(payload, now=time.time())
