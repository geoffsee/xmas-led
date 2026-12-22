"""Station metadata adapters and a monotonic ICY clock."""

from __future__ import annotations

import json
import math
import re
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
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "xmas-led"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        return None
    return parse_history(payload, now=time.time())


def parse_icy(block: bytes) -> dict[str, Any] | None:
    """Read iHeart song and interstitial tags from an ICY metadata block."""
    text = block.rstrip(b"\0").decode("utf-8", errors="replace")
    # A second iHeart format nests song_spot inside a quoted url field.
    text = text.replace('url="song_spot=', "song_spot=")
    fields = dict(re.findall(r'(\w+)="([^"]*)"', text))
    kind = fields.get("song_spot")
    if not kind:
        match = re.search(r"StreamTitle='(.*?)';", text)
        if not match or not match[1].strip():
            return None
        artist, sep, title = match[1].strip().partition(" - ")
        if not sep:
            title, artist = artist, ""
        return {
            "title": title.strip(),
            "artist": artist.strip(),
            "track_id": match[1],
            "duration": None,
            "station_music": True,
        }
    title = fields.get("text", "").strip()
    artist = text.partition("StreamTitle='")[2].partition(' - text="')[0].strip()
    if (
        kind == "F"
        and fields.get("title")
        and fields.get("artist", "").strip().lower() not in ("", "null")
    ):
        title = fields["title"].strip()
        artist = fields["artist"].strip()
    elif kind != "M":
        return {"title": "Station ID", "artist": "", "track_id": "break", "duration": None}
    if not title:
        return None
    duration = None
    length = fields.get("length", "")
    if re.fullmatch(r"\d{2}:\d{2}:\d{2}", length):
        h, m, s = map(int, length.split(":"))
        duration = h * 3600 + m * 60 + s
    track_id = fields.get("TPID")
    if not track_id or track_id == "0":
        track_id = fields.get("spEventID") or f"{artist}|{title}"
    # F tags can name real recordings inserted only in the web stream.
    return {
        "title": title,
        "artist": artist,
        "track_id": track_id,
        "duration": duration,
        "station_music": kind == "M",
    }


def stream_tags(url: str):
    """Yield one sample per ICY block, including empty heartbeat blocks."""
    request = urllib.request.Request(
        url, headers={"Icy-MetaData": "1", "User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        interval = int(response.headers.get("icy-metaint", "0"))
        if not 0 < interval <= 1024 * 1024:
            raise ValueError("No usable ICY metadata interval")
        while True:
            if len(response.read(interval)) != interval:
                raise EOFError("Stream ended")
            size = response.read(1)
            if not size:
                raise EOFError("Missing ICY block size")
            block = response.read(size[0] * 16)
            if len(block) != size[0] * 16:
                raise EOFError("Incomplete ICY block")
            yield parse_icy(block) if block else None


def _expired(track, elapsed):
    duration = track.get("duration") or 210
    if duration > 2000:
        duration /= 1000
    if not 1 <= duration <= 600:
        duration = 210
    return elapsed > duration + 8


def estimate_stream_time(history, delay=31.0):
    # The station wall clock led the stream by ~31s in a measured transition.
    # Only use this estimate when the actual transition was missed.
    elapsed = history.get("elapsed")
    if elapsed is None or not math.isfinite(elapsed):
        return None
    elapsed = max(0.0, elapsed - delay)
    if _expired(history, elapsed):
        return None
    return dict(history, elapsed=elapsed)


class StreamClock:
    """Time each song from its first embedded tag. History only seeds a mid-song join."""

    def __init__(self, delay=31.0):
        self.delay = delay
        self.track = None
        self.started = 0.0
        self.last_block = None

    def observe(self, tag, now, history=None):
        self.last_block = now
        if not tag or (
            self.track
            and self.track["track_id"] == tag["track_id"]
            and self.track.get("station_music") == tag.get("station_music")
        ):
            return False
        elapsed = 0.0
        if not self.track and history and history["track_id"] == tag["track_id"]:
            seed = estimate_stream_time(
                dict(history, duration=tag.get("duration") or history.get("duration")), self.delay
            )
            if seed:
                elapsed = seed["elapsed"]
        self.track = tag
        self.started = now - elapsed
        return True

    def current(self, now):
        if not self.track or self.last_block is None or now - self.last_block > 15:
            return None
        elapsed = max(0.0, now - self.started)
        if self.track["track_id"] != "break" and _expired(self.track, elapsed):
            return None
        return dict(self.track, elapsed=round(elapsed, 1))

    def needs_reconnect(self, now, connected):
        """Empty blocks prove transport health, not that song changes are arriving."""
        # Allow several blocks for a song tag after an initial station ID.
        if now - connected < 15:
            return False
        return self.current(now) is None or (
            self.track["track_id"] == "break" and now - self.started >= 15
        )


def parse_json(payload, fields, now):
    """Map dotted field paths to a track. Timestamps are Unix seconds."""

    def field(key):
        current = payload
        for part in fields.get(key, key).split("."):
            if not isinstance(current, dict):
                return None
            current = current.get(part)
        return current

    title = str(field("title") or "").strip()
    if not title:
        return None
    artist = str(field("artist") or "")
    elapsed = field("elapsed")
    if field("started_at") is not None:
        elapsed = now - float(field("started_at"))
    duration = field("duration")
    if elapsed is None or not math.isfinite(float(elapsed)) or float(elapsed) < 0:
        raise ValueError("JSON station requires elapsed or started_at")
    if duration is not None and not 0 < float(duration) <= 3600:
        raise ValueError("Invalid track duration")
    return {
        "title": title,
        "artist": artist,
        "track_id": str(field("track_id") or f"{artist}|{title}"),
        "duration": float(duration) if duration else None,
        "elapsed": float(elapsed),
    }


def current(profile, timeout=2, fresh=False):
    if profile.metadata == "icy":
        return None
    if profile.metadata == "iheart":
        url = profile.history_url
        if fresh:
            url += "?ts=" + str(int(time.time() // 5) * 5)
        return fetch_current(url, timeout=timeout)
    with urllib.request.urlopen(profile.history_url, timeout=timeout) as r:
        return parse_json(json.loads(r.read(262144)), profile.fields, time.time())
