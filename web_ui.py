#!/usr/bin/env python3
"""xmas-led: Art-Net web UI + solar dusk→dawn schedule in one process."""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import socket
import struct
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from arrangement import (
    arrangement_length,
    normalize_clips,
    resolve_clip,
)
from effects import MODE_CATEGORY, MODE_GROUPS, MODE_META, MODES, fresh_fx
from music.auto import adopt_station_track
from music.catalog import Catalog
from music.choreography import author
from music.clock import fresh_clock, resolve_playhead
from music.director import tick_supervisor
from music.follow import FOLLOWER
from music.midi import MidiLibrary
from music.performance import render_port, station_scene, tempo_at
from music.rotation import Rotation
from music.show import (
    MusicError,
    apply_music_action,
    fresh_music,
    note_manual_control,
    pause_transport,
    play_transport,
    ports_for_frame,
    prepare_activation,
    public_music,
    saved_clock_fields,
    stop_transport,
)
from music.source import BREEZE
from music.stage import Stage
from music.tempo import BeatLock
from pi.pixel_output import GentleOutput, rgb_bytes
from radio_sync import clock as fm
from radio_sync.profile import Profile
from radio_sync.rds import select as select_rds
from radio_sync.scheduler import Scheduler
from radio_sync.station import StreamClock, stream_tags
from radio_sync.station import current as fetch_current
from sun import lighting_window

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
HTTP_HOST = "0.0.0.0"
HTTP_PORT = 8069
PIXELS = 150
REFRESH_HZ = 60

_state_lock = threading.Lock()
_rotation = Rotation(Path(__file__).with_name("rotation.sqlite3"))
_beat = BeatLock()
_preview = {"frames": [], "label": "Starting"}
_learn = os.getenv("XMAS_LED_LEARN") == "1"
_state = {
    "target_ip": TARGET_IP,
    "pixels": PIXELS,
    "color_order": "GRB",
    "mode": "candycane",
    "speed": 0.8,
    "ports": {
        "1": {"universe": 0, "pixels": 150, "r": 180, "g": 40, "b": 28, "enabled": True},
        "2": {"universe": 1, "pixels": 150, "r": 20, "g": 90, "b": 55, "enabled": True},
    },
    "streaming": True,
    "schedule_enabled": True,
    "force_on": False,
    "schedule_active": True,
    "schedule_on": "",
    "schedule_off": "",
    "last_send_ok": True,
    "last_error": "",
    "effect_name": "candycane",
    "arrangement": {
        "playing": False,
        "loop": True,
        "t0": None,
        "offset": 0.0,
        "clips": [],
        "events": [],
        "notes": [],
        "sections": [],
        "clock": fresh_clock(),
    },
    "music": fresh_music(),
    "render_late_ms": 0.0,
}

_schedule = {
    "latitude": 40.7128,
    "longitude": -74.006,
    "timezone": "America/New_York",
    "on_offset_minutes": -20.0,
    "off_offset_minutes": 20.0,
}

# Per-effect scratch (artnet thread only)
_fx = fresh_fx()
_fx["t0"] = time.perf_counter()
# Extra black Art-Net frames for orphan universes (LeDMX holds last frame).
_fx["hard_blackout_frames"] = 0


def _snapshot_locked() -> dict:
    now = time.perf_counter()
    snap = dict(_state)
    snap["radio"] = _radio.public()
    snap["radio"]["rds_title"] = bool(_state["music"].get("rds_title"))
    snap["arrangement"] = _arrangement_public(_state["arrangement"])
    snap["music"] = public_music(_state["music"], _state["arrangement"], now)
    return snap


def _publish_follow(
    position: float, features: dict | None, confidence: float, error: str = ""
) -> None:
    """WAV follower callback. Updates the musical clock; does not render."""
    now = time.perf_counter()
    with _state_lock:
        music = _state["music"]
        if (
            (music.get("fm_timing") or music.get("rds_title"))
            and music.get("source_kind") == "stream"
            and not music.get("manual_hold")
        ):
            return
        if music.get("manual_hold") or not music.get("autonomous") or music.get("finished"):
            if features is not None and not music.get("manual_hold"):
                music["features"] = features
            if error:
                music["error"] = error
            return
        if features is not None:
            music["features"] = features
            if music.get("source_kind") == "stream":
                _beat.observe(features, now)
                music["error"] = ""
        if error:
            music["error"] = error
        arrangement = _state["arrangement"]
        # A live stream publishes features only. Recording position stays put
        # until a prepared show is aligned.
        if music.get("source_kind") == "stream" and not music.get("aligned"):
            if not music.get("station_show"):
                music["confidence"] = min(float(confidence), 0.35)
            return
        if arrangement.get("playing") or music.get("suspended"):
            clock = arrangement.setdefault("clock", fresh_clock())
            clock["source"] = "external"
            clock["follow"] = "measured"
            clock["position"] = float(position)
            clock["updated_at"] = now
            clock["confidence"] = float(confidence)
            music["confidence"] = float(confidence)


_SHOW_CATALOG = Catalog(Path(__file__).resolve().parent / "shows")


def _open_midi_library() -> MidiLibrary:
    override = os.environ.get("XMAS_LED_MIDI")
    root = Path(override) if override else Path(__file__).resolve().parent / "midi"
    # A missing stick must not hide the copies already on the card.
    if override and not root.is_dir():
        root = Path(__file__).resolve().parent / "midi"
    library = MidiLibrary(root)
    library.scan()
    return library


_MIDI_LIBRARY = _open_midi_library()


STATION_POLL_SECONDS = 2.0
_station_wakeup = threading.Event()


_default_radio = {
    "name": BREEZE["name"],
    "id": "WNOH",
    "frequency_mhz": 105.3,
    "stream_url": BREEZE["stream"],
    "metadata": {
        "provider": "iheart",
        "station_id": BREEZE["iheart_id"],
        "stream_delay_seconds": 31,
    },
}
_profile = Profile.read(_default_radio)
_radio = Scheduler(_profile)
_stream_clock = StreamClock(_profile.stream_delay)


def _sync_active():
    return bool(
        _using_station()
        and _state.get("streaming")
        and _state.get("schedule_active")
        and _state["music"].get("autonomous")
        and not _state["music"].get("manual_hold")
    )


def _watch_rds(stop):
    """Keep the shared receiver open between short calibration captures."""
    live = _radio.live
    live.rds.changed = _station_wakeup
    while not stop.is_set():
        with _state_lock:
            active = _sync_active() and _radio.enabled
        if active:
            try:
                with live.subscribe() as read:
                    while not stop.is_set():
                        mode, _, _ = read()
                        # Yield the idle tuner for periodic HD1 rechecks. Active
                        # listeners and calibration keep their subscription.
                        if (
                            mode == "Analog FM"
                            and live.next_hd_probe
                            and time.monotonic() >= live.next_hd_probe
                        ):
                            break
                        with _state_lock:
                            if not _sync_active() or not _radio.enabled:
                                break
            except (RuntimeError, TimeoutError):
                pass
        stop.wait(2)


def _watch_fm():
    while True:
        with _state_lock:
            active = _sync_active()
        if _radio.run_once(active):
            _station_wakeup.set()
        _radio.wake.wait(2)
        _radio.wake.clear()


def _using_station() -> bool:
    music = _state["music"]
    return music.get("source_kind") == "stream" and music.get("source_label") == _profile.stream


def _follow_stream_once(history):
    connected = time.perf_counter()
    with contextlib.closing(stream_tags(_profile.stream)) as tags:
        saw_tag = False
        for tag in tags:
            with _state_lock:
                if not _using_station():
                    return
                now = time.perf_counter()
                if tag:
                    tag = dict(tag, observed_transition=saw_tag)
                    saw_tag = True
                if _stream_clock.observe(tag, now, history):
                    _station_wakeup.set()
                if _stream_clock.needs_reconnect(now, connected):
                    _station_wakeup.set()
                    print("Refreshing stale station metadata connection", flush=True)
                    return


def _watch_stream_tags() -> None:
    """Follow the station audio independently of the delayed history endpoint."""
    global _stream_clock
    while True:
        with _state_lock:
            active = _using_station() and _profile.metadata != "json"
            if not active:
                _stream_clock = StreamClock(_profile.stream_delay)
        if not active:
            time.sleep(0.5)
            continue
        try:
            history = fetch_current(_profile, timeout=2)
        except Exception:
            history = None
        try:
            _follow_stream_once(history)
        except Exception as exc:
            # Keep the worker alive across truncated HTTP responses and parser errors.
            print(f"Station stream metadata unavailable: {exc}", flush=True)
            time.sleep(3)


def _refresh_now_playing() -> None:
    with _state_lock:
        if not _using_station():
            return
        timing = _radio.sample(time.time()) if _sync_active() else None
        source = _state["music"]["source_label"]
        live = (
            _stream_clock.current(time.perf_counter()) if _using_station() and not timing else None
        )
    track = None
    error = ""
    if not live:
        try:
            track = fetch_current(_profile, timeout=2, fresh=bool(timing))
        except Exception as exc:
            error = str(exc)
    with _state_lock:
        if not _using_station() or _state["music"]["source_label"] != source:
            return
        live = _stream_clock.current(time.perf_counter())
        if not _sync_active():
            timing = None
        track, timing = fm.position(
            _profile, track, live, timing, following_fm=_sync_active() and _radio.enabled
        )
        rds = _radio.live.rds if _radio.live and _radio.enabled and _sync_active() else None
        track, timing, identified = select_rds(
            rds.current(time.monotonic()) if rds else None, track, timing
        )
        if not track:
            error = error or "Waiting for fresh station metadata"
            track = {"title": "Station ID", "artist": "", "track_id": "waiting"}
        music = _state["music"]
        timing = (
            timing
            if _using_station() and music.get("autonomous") and not music.get("manual_hold")
            else None
        )
        if bool(music.get("fm_timing")) != bool(timing) and not music.get("manual_hold"):
            music["station_track"] = ""
            _beat.reset()
        music["rds_title"] = identified
        music["fm_timing"] = timing
        if timing or identified:
            music["features"] = None
        changed = adopt_station_track(
            _state["music"],
            _state["arrangement"],
            track,
            _SHOW_CATALOG,
            time.perf_counter(),
            MODES,
            _MIDI_LIBRARY,
        )
        if changed:
            _beat.reset()
        if track["track_id"] == "waiting":
            _state["music"]["meta_error"] = error
        snapshot = dict(_state["music"])
    _rotation.observe(track, snapshot, _MIDI_LIBRARY, _SHOW_CATALOG, _learn)


def _now_playing_poll() -> None:
    """Refresh the station title. Failures stay in meta_error and do not stop Art-Net."""
    delay = STATION_POLL_SECONDS
    retry_at = 0.0
    while True:
        _station_wakeup.wait(delay)
        _station_wakeup.clear()
        started = time.monotonic()
        with _state_lock:
            listening = _state["music"].get("source_kind") == "stream"
        if listening:
            try:
                _refresh_now_playing()
                with _state_lock:
                    reconnect = (
                        _using_station()
                        and _state["music"].get("autonomous")
                        and not _state["music"].get("manual_hold")
                    )
                if reconnect and started >= retry_at and not FOLLOWER.running():
                    retry_at = started + 15
                    FOLLOWER.start_stream(_profile.stream, _publish_follow)
            except Exception as exc:
                with _state_lock:
                    _state["music"]["meta_error"] = str(exc)
                print(f"Station update failed: {exc}", flush=True)
        delay = max(0.25, STATION_POLL_SECONDS - (time.monotonic() - started))


def _music_supervisor() -> None:
    while True:
        time.sleep(0.4)
        try:
            with _state_lock:
                tick_supervisor(_state["music"], _state["arrangement"], time.perf_counter())
        except Exception as exc:
            with _state_lock:
                _state["music"]["error"] = str(exc)


def _reset_fx_scratch() -> None:
    """Drop particle state after a musical seek. Keep the process clock and blackout."""
    blackout = _fx.get("hard_blackout_frames", 0)
    started = _fx.get("t0")
    poles = _fx.get("poles", {})
    _fx.clear()
    _fx["poles"] = poles
    _fx.update(fresh_fx())
    _fx["hard_blackout_frames"] = blackout
    _fx["t0"] = started


def build_artdmx(universe: int, data: bytes) -> bytes:
    length = len(data)
    if length % 2:
        data = data + b"\x00"
        length += 1
    return (
        b"Art-Net\x00"
        + struct.pack("<H", 0x5000)
        + b"\x00\x0e"
        + b"\x00\x00"
        + struct.pack("<H", universe)
        + struct.pack(">H", length)
        + data
    )


def port_pixel_count(port: dict, default: int) -> int:
    """Per-port length, falling back to the shared default (1..170)."""
    raw = port.get("pixels", default)
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = default
    return max(1, min(170, n))


def _arrangement_playhead(arr: dict, now: float | None = None) -> float:
    return resolve_playhead(arr, time.perf_counter() if now is None else now)


def _arrangement_public(arr: dict) -> dict:
    """API-facing arrangement snapshot (no raw perf_counter t0)."""
    clips = list(arr.get("clips") or [])
    length = arrangement_length(clips)
    ph = _arrangement_playhead(arr)
    clip = resolve_clip(clips, ph, loop=bool(arr.get("loop", True)))
    return {
        "playing": bool(arr.get("playing")),
        "loop": bool(arr.get("loop", True)),
        "offset": float(arr.get("offset") or 0.0),
        "clips": clips,
        "playhead": ph,
        "length": length,
        "clip_id": clip["id"] if clip else None,
        "clip_mode": clip["mode"] if clip else None,
        "events": list(arr.get("events") or []),
        "sections": list(arr.get("sections") or []),
        "clock": {
            "source": str((arr.get("clock") or {}).get("source") or "internal"),
            "rate": float((arr.get("clock") or {}).get("rate") or 1.0),
            "confidence": float((arr.get("clock") or {}).get("confidence") or 0.0),
            "sync_offset": float((arr.get("clock") or {}).get("sync_offset") or 0.0),
            "follow": str((arr.get("clock") or {}).get("follow") or "free"),
            "position": ph,
        },
    }


def _pause_arrangement_locked(arr: dict) -> None:
    """Freeze playhead into offset (caller holds _state_lock)."""
    pause_transport(arr, time.perf_counter())


def _apply_arrangement_body(body: dict) -> None:
    """Merge arrangement fields from a POST body (caller holds _state_lock)."""
    arr = _state["arrangement"]
    if "arrangement" in body and isinstance(body["arrangement"], dict):
        src = body["arrangement"]
    else:
        src = {}

    if "clips" in src:
        arr["clips"] = normalize_clips(src.get("clips") or [], allowed_modes=MODES)
    if "loop" in src:
        arr["loop"] = bool(src["loop"])

    action = str(src.get("action") or body.get("arrangement_action") or "").lower()
    if "events" in src:
        from music.events import normalize_events

        arr["events"] = normalize_events(src.get("events") or [])
    if action == "play":
        play_transport(arr, time.perf_counter())
    elif action == "pause":
        _pause_arrangement_locked(arr)
    elif action == "stop":
        stop_transport(arr)
    else:
        if "playing" in src:
            want = bool(src["playing"])
            if want and not arr["playing"] and arr["clips"]:
                if "offset" in src:
                    with contextlib.suppress(TypeError, ValueError):
                        arr["offset"] = max(0.0, float(src["offset"]))
                play_transport(arr, time.perf_counter())
            elif not want and arr["playing"]:
                _pause_arrangement_locked(arr)
        elif "offset" in src and not arr["playing"]:
            with contextlib.suppress(TypeError, ValueError):
                arr["offset"] = max(0.0, float(src["offset"]))


def _refresh_schedule() -> tuple[bool, bool]:
    """Update schedule_* fields. Returns (want_output, schedule_gate_open)."""
    with _state_lock:
        streaming = _state["streaming"]
        schedule_enabled = _state["schedule_enabled"]
        force_on = _state["force_on"]
        lat = _schedule["latitude"]
        lon = _schedule["longitude"]
        tz_name = _schedule["timezone"]
        on_off = _schedule["on_offset_minutes"]
        off_off = _schedule["off_offset_minutes"]

    if force_on or not schedule_enabled:
        active = True
        on_s = off_s = "manual"
    else:
        now = datetime.now(ZoneInfo(tz_name))
        active, window_on, window_off, _rise, _set = lighting_window(
            now, lat, lon, tz_name, on_off, off_off
        )
        on_s = window_on.strftime("%Y-%m-%d %H:%M")
        off_s = window_off.strftime("%Y-%m-%d %H:%M")

    with _state_lock:
        _state["schedule_active"] = active
        _state["schedule_on"] = on_s
        _state["schedule_off"] = off_s

    want = bool(streaming and active)
    return want, active


def wled_address(value):
    if isinstance(value, str) and not value.strip():
        return ""
    try:
        addr = ipaddress.IPv4Address(str(value).strip())
        if not (addr.is_multicast or addr.is_unspecified or addr.is_reserved or addr.is_loopback):
            return str(addr)
    except ValueError:
        pass
    raise ValueError("Enter a WLED unicast IPv4 address or leave it blank.")


def send_outputs(sock, ports, frames, ip, order, previous, blackout=False):
    """Send both guarded strips, clearing retired routes before switching receivers."""
    packets = {}
    for key, frame in zip(("1", "2"), frames, strict=True):
        port = ports[key]
        wled = port.get("wled_ip")
        route = (wled or ip, int(port["universe"]))
        # WLED Multi RGB handles the physical strip's byte order on the ESP32.
        packets[route] = rgb_bytes(frame, "RGB" if wled else order)
    if blackout:
        for uni in range(4):
            packets.setdefault((ip, uni), bytes(510))
    error = None
    for host, uni in previous.keys() - packets.keys():
        length = previous.pop((host, uni))
        try:
            sock.sendto(build_artdmx(uni, bytes(length)), (host, ARTNET_PORT))
        except OSError as exc:
            error = exc
    for route, data in packets.items():
        host, uni = route
        size = len(data)
        # Clear any trailing pixels left from a longer mapping.
        data = data.ljust(previous.get(route, 0), b"\0")
        try:
            sock.sendto(build_artdmx(uni, data), (host, ARTNET_PORT))
            previous[route] = size
        except OSError as exc:
            error = exc
    if error:
        raise error


def artnet_loop(stop=None) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    interval = 1.0 / REFRESH_HZ
    next_frame = time.perf_counter()
    last_sched = 0.0
    was_on: bool | None = None
    stage = Stage()
    palette = GentleOutput()
    global _preview
    preview_due = 0.0
    previous_routes = {}
    last_destinations = {}
    try:
        while stop is None or not stop.is_set():
            now_mono = time.perf_counter()
            if now_mono - last_sched > 1.0 or was_on is None:
                want_output, _ = _refresh_schedule()
                last_sched = now_mono
            else:
                with _state_lock:
                    want_output = bool(_state["streaming"] and _state["schedule_active"])

            with _state_lock:
                ip = _state["target_ip"]
                default_pixels = _state["pixels"]
                order = _state["color_order"]
                mode = _state["mode"]
                speed = _state["speed"]
                ports = {k: dict(v) for k, v in _state["ports"].items()}
                arr = _state["arrangement"]
                music = _state["music"]
                ph = _arrangement_playhead(arr)
                looping = bool(arr.get("loop", True))
                if (
                    arr.get("playing")
                    and arr.get("clips")
                    and not looping
                    and ph >= arrangement_length(arr["clips"])
                ):
                    _pause_arrangement_locked(arr)
                    arr["offset"] = arrangement_length(arr["clips"])
                    if (
                        music.get("autonomous")
                        and not music.get("manual_hold")
                        and str((arr.get("clock") or {}).get("source") or "") == "external"
                    ):
                        music["finished"] = True
                        music["on_break"] = bool(music.get("station_show"))
                        music["operating_mode"] = (
                            "choreographed" if music.get("station_show") else "ambient"
                        )
                        music["override_mode"] = "candycane"
                        music["override_speed"] = 0.4 if music.get("station_show") else 0.6
                        music["suspended"] = False
                use_override = (
                    bool(music.get("override_mode"))
                    and bool(music.get("autonomous"))
                    and not music.get("manual_hold")
                    and not (arr.get("playing") and music.get("operating_mode") == "choreographed")
                )
                notes = arr.get("notes") or ()
                features = music.get("features") if isinstance(music.get("features"), dict) else {}
                live = (
                    music.get("autonomous")
                    and not music.get("manual_hold")
                    and music.get("auto_show")
                )
                directed = None
                identity = None
                label = music["operating_mode"].title()
                level, motion, beat, locked = 1.0, "off", 0.0, False
                if live and music.get("on_break"):
                    label, level = "Station break", 0.28
                    identity = ("break", label)
                elif live and music.get("station_show") and arr["playing"]:
                    if music.get("fm_timing") or music.get("rds_title"):
                        features = {}
                    else:
                        ph, beat, locked = _beat.timing(
                            now_mono,
                            ph,
                            tempo_at(arr, ph, music.get("bpm")),
                            arr["clock"].get("sync_offset", 0),
                        )
                    # The average and interpolation together delay motion by one period.
                    length = arrangement_length(arr["clips"])
                    future = min(ph + GentleOutput.PERIOD, max(ph, length - 0.001))
                    if locked:
                        beat += (future - ph) * tempo_at(arr, ph, music.get("bpm")) / 60
                    ph = future
                    label, level, motion, beat, directed = station_scene(
                        arr, ph, length, features, beat, locked
                    )
                    identity = (
                        music["station_track"],
                        label,
                        directed["section"]["start"] if directed else None,
                    )
                plans = ports_for_frame(
                    manual_mode=mode,
                    base_speed=float(speed),
                    playhead=ph,
                    playing=bool(arr.get("playing")),
                    loop=looping,
                    clips=arr.get("clips") or [],
                    events=[] if identity else arr.get("events") or [],
                    clock_source=str((arr.get("clock") or {}).get("source") or "internal"),
                    override_mode=music.get("override_mode") if use_override else None,
                    override_speed=music.get("override_speed") if use_override else None,
                    chart_bpm=music.get("bpm"),
                    heard_bpm=None if identity else features.get("bpm"),
                )
                playing = bool(arr.get("playing"))
                synced = plans["1"]["effect_time"]
                if synced is not None:
                    previous = _fx.get("music_t")
                    if previous is not None and synced < float(previous) - 0.35:
                        _reset_fx_scratch()
                    _fx["music_t"] = synced

            if was_on is None or want_output != was_on:
                was_on = want_output

            try:
                rendered = []
                for idx, key in enumerate(("1", "2")):
                    p = ports[key]
                    pixels = port_pixel_count(p, default_pixels)
                    if not want_output or not p.get("enabled", True):
                        frame = [(0, 0, 0)] * pixels
                    else:
                        plan = plans[key]
                        solid = plan["color"] or (int(p["r"]), int(p["g"]), int(p["b"]))
                        effect_time = plan["effect_time"]
                        t = (
                            float(effect_time)
                            if effect_time is not None
                            else time.perf_counter() - _fx["t0"]
                        )
                        frame = render_port(plan, pixels, t, idx, solid, _fx, notes, directed)
                    active = identity if want_output and p.get("enabled", True) else None
                    layers = directed["section"].get("layers") if directed else None
                    frame = stage.paint(frame, idx, active, now_mono, level, motion, beat, layers)
                    rendered.append(frame)
                off = {
                    i for i, frame in enumerate(rendered)
                    if not want_output or not ports[str(i + 1)].get("enabled", True)
                    or (not live and not playing and mode == "solid" and not any(map(max, frame)))
                }
                # Fade a newly selected strip up from black without interrupting its partner.
                for idx, key in enumerate(("1", "2")):
                    port = ports[key]
                    destination = (port.get("wled_ip") or ip, port["universe"])
                    if idx in last_destinations and last_destinations[idx] != destination:
                        off.add(idx)
                    last_destinations[idx] = destination
                blackout = _fx["hard_blackout_frames"] > 0
                if blackout:
                    off = {0, 1}
                    _fx["hard_blackout_frames"] -= 1
                guarded = palette.apply(rendered, now_mono, off=off)
                if now_mono >= preview_due:
                    frames = [rgb_bytes(frame, "RGB").hex() for frame in guarded]
                    preview_due = now_mono + 0.09
                    _preview = {
                        "frames": frames,
                        "label": label if want_output else "Output off",
                        "locked": locked,
                        "brightness": round(100 * max(max(map(max, f)) for f in guarded) / 255),
                    }
                send_outputs(sock, ports, guarded, ip, order, previous_routes, blackout)
                with _state_lock:
                    _state["last_send_ok"] = True
                    _state["last_error"] = ""
                    _state["effect_name"] = mode if want_output else "off"
                    late = next_frame - time.perf_counter()
                    _state["render_late_ms"] = 0.0 if late >= 0 else round(-late * 1000.0, 2)
            except OSError as exc:
                with _state_lock:
                    _state["last_send_ok"] = False
                    _state["last_error"] = str(exc)

            next_frame += interval
            delay = next_frame - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                next_frame = time.perf_counter()
    finally:
        sock.close()


def load_config(path: Path) -> None:
    global _profile, _radio, _stream_clock
    cfg = json.loads(path.read_text()) if path.is_file() else {}
    config = cfg.get("radio", _default_radio)
    _profile = Profile.read(config)
    _radio = Scheduler(_profile)
    _stream_clock = StreamClock(_profile.stream_delay)
    with _state_lock:
        if "target_ip" in cfg:
            _state["target_ip"] = str(cfg["target_ip"])
        if "pixels" in cfg:
            _state["pixels"] = int(cfg["pixels"])
        if "color_order" in cfg:
            _state["color_order"] = str(cfg["color_order"]).upper()
        if "mode" in cfg and str(cfg["mode"]).lower() in MODES:
            _state["mode"] = str(cfg["mode"]).lower()
        if "speed" in cfg:
            _state["speed"] = float(cfg["speed"])
        ports = cfg.get("ports") or {}
        _fx["poles"] = {}
        for key in ("1", "2"):
            if key not in ports or not isinstance(ports[key], dict):
                continue
            pc = ports[key]
            _fx["poles"][key] = {
                "turns": float(pc.get("turns", 30)),
                "phase": float(pc.get("phase", 0)),
                "reverse": bool(pc.get("reverse", False)),
            }
            _state["ports"][key]["wled_ip"] = wled_address(pc.get("wled_ip", ""))
            if "universe" in pc:
                _state["ports"][key]["universe"] = int(pc["universe"])
            if "pixels" in pc:
                _state["ports"][key]["pixels"] = max(1, min(170, int(pc["pixels"])))
        raw_arr = cfg.get("arrangement")
        if isinstance(raw_arr, dict):
            clips = normalize_clips(raw_arr.get("clips") or [], allowed_modes=MODES)
            _state["arrangement"]["clips"] = clips
            _state["arrangement"]["loop"] = bool(raw_arr.get("loop", True))
            # Safe default: do not auto-start unless explicitly requested.
            want_play = bool(raw_arr.get("playing", False)) and bool(clips)
            _state["arrangement"]["playing"] = want_play
            _state["arrangement"]["t0"] = time.perf_counter() if want_play else None
            try:
                _state["arrangement"]["offset"] = max(0.0, float(raw_arr.get("offset", 0.0)))
            except (TypeError, ValueError):
                _state["arrangement"]["offset"] = 0.0
            saved_clock_fields(_state["arrangement"], raw_arr, time.perf_counter())
    loc = cfg.get("location") or {}
    sched = cfg.get("schedule") or {}
    if "latitude" in loc:
        _schedule["latitude"] = float(loc["latitude"])
    if "longitude" in loc:
        _schedule["longitude"] = float(loc["longitude"])
    if "timezone" in loc:
        _schedule["timezone"] = str(loc["timezone"])
    if "on_offset_minutes" in sched:
        _schedule["on_offset_minutes"] = float(sched["on_offset_minutes"])
    if "off_offset_minutes" in sched:
        _schedule["off_offset_minutes"] = float(sched["off_offset_minutes"])


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>xmas-led</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Syne:wght@600;700;800&family=Public+Sans:opsz,wght@9..40,400;9..40,500;9..40,600&display=swap" rel="stylesheet" />
<style>
:root {
  --ink: #101613;
  --mute: #4a5a50;
  --line: rgba(16, 22, 19, 0.12);
  --panel: rgba(255, 252, 247, 0.55);
  --ice: #b9d7d2;
  --fir: #1f6b4a;
  --fir-hot: #27855c;
  --berry: #b1332c;
  --paper: #f7f3ec;
}

* {
  box-sizing: border-box;
}
html,
body {
  height: 100%;
  margin: 0;
}
body {
  font-family: "Public Sans", system-ui, sans-serif;
  color: var(--ink);
  background-color: #d9e2dc;
  background-image:
    radial-gradient(ellipse 900px 520px at 8% -10%, rgba(185, 215, 210, 0.9), transparent 60%),
    radial-gradient(ellipse 700px 480px at 92% 8%, rgba(177, 51, 44, 0.18), transparent 55%),
    radial-gradient(ellipse 600px 400px at 70% 100%, rgba(31, 107, 74, 0.2), transparent 50%),
    linear-gradient(160deg, #e7eee9 0%, #d5dfd8 48%, #cfd6cf 100%);
  background-attachment: fixed;
  overflow-x: hidden;
}

/* soft moving light */
body::before {
  content: "";
  position: fixed;
  inset: -20%;
  background:
    radial-gradient(circle at 30% 40%, rgba(255, 255, 255, 0.35), transparent 28%),
    radial-gradient(circle at 70% 60%, rgba(185, 215, 210, 0.25), transparent 30%);
  animation: drift 18s ease-in-out infinite alternate;
  pointer-events: none;
  z-index: 0;
}

.wrap {
  position: relative;
  z-index: 1;
  max-width: 1120px;
  margin: 0 auto;
  padding: clamp(1.5rem, 4vw, 3rem) 1.25rem 3.5rem;
}

.hero {
  display: grid;
  gap: 1rem;
  margin-bottom: 1.75rem;
  animation: enter 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) both;
}

.brand {
  font-family: "Syne", sans-serif;
  font-weight: 800;
  font-size: clamp(3.4rem, 12vw, 6.5rem);
  line-height: 0.86;
  letter-spacing: -0.045em;
  margin: 0;
}
.brand span {
  display: inline-block;
  background: linear-gradient(120deg, var(--ink) 20%, var(--fir) 55%, var(--berry) 110%);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}

.lede {
  margin: 0;
  max-width: 28rem;
  font-size: 1.05rem;
  line-height: 1.45;
  color: var(--mute);
}

.status {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem 1.1rem;
  align-items: center;
  font-size: 0.82rem;
  color: var(--mute);
  animation: enter 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) 0.08s both;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.35rem 0.7rem;
  border: 1px solid var(--line);
  background: var(--panel);
  backdrop-filter: blur(12px);
  border-radius: 0.4rem;
}
.live {
  width: 0.45rem;
  height: 0.45rem;
  border-radius: 50%;
  background: var(--fir);
  animation: pulse 2.2s ease-in-out infinite;
}
.live.bad {
  background: var(--berry);
  animation: none;
}

.modes {
  margin: 1.75rem 0 1.1rem;
  animation: enter 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) 0.12s both;
}
.modes-label {
  font-size: 0.68rem;
  font-weight: 600;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--mute);
  margin: 0 0 0.7rem;
}
.mode-groups {
  display: grid;
  gap: 0.7rem;
}
.mode-group {
  display: grid;
  grid-template-columns: 5.6rem 1fr;
  gap: 0.55rem 0.75rem;
  align-items: start;
}
@media (max-width: 640px) {
  .mode-group {
    grid-template-columns: 1fr;
    gap: 0.3rem;
  }
}
.mode-group h3 {
  margin: 0.35rem 0 0;
  font-size: 0.68rem;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--mute);
}
.mode-group h3::before {
  content: "";
  display: inline-block;
  width: 0.45rem;
  height: 0.45rem;
  border-radius: 2px;
  margin-right: 0.4rem;
  vertical-align: -1px;
  background: var(--swatch, var(--fir));
}
.mode-group.cat-classic h3 {
  --swatch: #1f6b4a;
}
.mode-group.cat-helix h3 {
  --swatch: #8a3a32;
}
.mode-group.cat-pair h3 {
  --swatch: #1d4e6b;
}
.mode-group.cat-atmosphere h3 {
  --swatch: #3d5a7a;
}
.mode-group.cat-porch h3,
.mode-group.cat-shows h3 {
  --swatch: #8a6232;
}
.mode-rail {
  display: flex;
  flex-wrap: wrap;
  gap: 0.32rem;
}
.mode-rail button {
  font: inherit;
  font-weight: 500;
  font-size: 0.8rem;
  border: 1px solid var(--line);
  background: rgba(255, 252, 247, 0.45);
  color: var(--ink);
  padding: 0.32rem 0.62rem;
  border-radius: 999px;
  cursor: grab;
  transition:
    background 0.15s ease,
    border-color 0.15s ease,
    transform 0.15s ease;
}
.mode-rail button:hover {
  border-color: rgba(16, 22, 19, 0.28);
  background: rgba(255, 252, 247, 0.85);
}
.mode-rail button.active {
  background: var(--ink);
  border-color: var(--ink);
  color: var(--paper);
}

.arrange {
  margin: 0 0 1.4rem;
  border: 1px solid var(--line);
  background: rgba(255, 252, 247, 0.62);
  backdrop-filter: blur(16px);
  border-radius: 1.05rem;
  padding: 0.95rem 1rem 0.85rem;
  box-shadow: 0 18px 40px rgba(16, 22, 19, 0.06);
  animation: enter 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) 0.15s both;
}
.arrange-head {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 0.75rem 1rem;
  margin-bottom: 0.75rem;
}
@media (max-width: 760px) {
  .arrange-head {
    grid-template-columns: 1fr;
  }
}
.arrange-title {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
}
.arrange-title strong {
  font-family: "Syne", sans-serif;
  font-size: 1.15rem;
  letter-spacing: -0.03em;
}
.arrange-title span {
  font-size: 0.75rem;
  color: var(--mute);
}
.arrange-clock {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  letter-spacing: -0.02em;
  font-size: 1.05rem;
  text-align: right;
}
.arrange-clock small {
  display: block;
  font-size: 0.72rem;
  font-weight: 500;
  color: var(--mute);
  letter-spacing: 0.04em;
}
.arrange-transport {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem;
  justify-content: center;
}
.arrange-transport button {
  font: inherit;
  font-weight: 600;
  font-size: 0.78rem;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  border: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.55);
  color: var(--ink);
  height: 2.15rem;
  padding: 0 0.85rem;
  border-radius: 999px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
}
.arrange-transport button svg {
  display: block;
}
.arrange-transport button.accent {
  background: var(--ink);
  border-color: var(--ink);
  color: var(--paper);
}
.arrange-transport button.accent.is-live {
  background: var(--fir);
  border-color: var(--fir);
}
.arrange-transport label.loop-toggle {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  height: 2.15rem;
  padding: 0 0.75rem;
  border-radius: 999px;
  border: 1px solid var(--line);
  font-size: 0.78rem;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--mute);
  user-select: none;
}
.arrange-transport label.loop-toggle:has(input:checked) {
  color: var(--ink);
  background: rgba(255, 255, 255, 0.7);
}
.arrange-scroll {
  overflow-x: auto;
  border-radius: 0.7rem;
  background: #121815;
  border: 1px solid rgba(16, 22, 19, 0.35);
}
.arrange-track {
  position: relative;
  height: 148px;
  min-width: 100%;
}
.arrange-ruler {
  position: absolute;
  inset: 0 0 auto 0;
  height: 26px;
  pointer-events: none;
  color: rgba(247, 243, 236, 0.55);
  font-size: 0.62rem;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.04em;
  background: linear-gradient(#1a211d, #161c19);
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}
.arrange-ruler span {
  position: absolute;
  top: 6px;
  transform: translateX(4px);
}
.arrange-ruler span::after {
  content: "";
  position: absolute;
  left: -4px;
  top: 14px;
  width: 1px;
  height: 6px;
  background: rgba(255, 255, 255, 0.28);
}
.arrange-ruler span.section {
  top: 1px;
  color: rgba(247, 243, 236, 0.9);
  font-size: 0.58rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.arrange-ruler span.section::after {
  height: 18px;
  background: rgba(255, 220, 160, 0.45);
}
.arrange-lanes {
  position: absolute;
  left: 8px;
  right: 8px;
  top: 34px;
  bottom: 8px;
  display: grid;
  grid-template-rows: 1fr 1fr;
  gap: 6px;
}
.lane-row {
  display: grid;
  grid-template-columns: 92px 1fr;
  gap: 8px;
  min-height: 0;
}
.lane-label {
  display: flex;
  flex-direction: column;
  justify-content: center;
  color: rgba(247, 243, 236, 0.78);
  font-size: 0.68rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  line-height: 1.25;
}
.lane-label strong {
  font-size: 0.78rem;
  letter-spacing: 0.02em;
  text-transform: none;
  font-weight: 600;
}
.arrange-lane {
  position: relative;
  border-radius: 0.4rem;
  background:
    repeating-linear-gradient(
      90deg,
      rgba(255, 255, 255, 0.04) 0,
      rgba(255, 255, 255, 0.04) 1px,
      transparent 1px,
      transparent 80px
    ),
    #1c2420;
  overflow: hidden;
}
.arr-empty {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: rgba(247, 243, 236, 0.42);
  font-size: 0.82rem;
  pointer-events: none;
}
.arr-clip {
  position: absolute;
  top: 6px;
  bottom: 6px;
  border-radius: 0.4rem;
  color: #f7faf8;
  overflow: hidden;
  cursor: grab;
  user-select: none;
  touch-action: none;
  box-shadow: 0 8px 16px rgba(0, 0, 0, 0.18);
  border: 1px solid rgba(255, 255, 255, 0.16);
}
.arr-clip.cat-classic {
  background: linear-gradient(180deg, #2f8a60, #1b5a3c);
}
.arr-clip.cat-helix {
  background: linear-gradient(180deg, #c45a4e, #7d2e28);
}
.arr-clip.cat-pair {
  background: linear-gradient(180deg, #3d7ea3, #1d4e6b);
}
.arr-clip.cat-atmosphere {
  background: linear-gradient(180deg, #6d88ab, #314864);
}
.arr-clip.cat-porch,
.arr-clip.cat-shows {
  background: linear-gradient(180deg, #c4924a, #7a5524);
}
.arr-clip.selected {
  outline: 2px solid #f4f1ea;
  outline-offset: 2px;
}
.clip-body {
  height: 100%;
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 0 0.7rem;
  pointer-events: none;
  min-width: 0;
}
.clip-name {
  font-size: 0.78rem;
  font-weight: 600;
  letter-spacing: -0.01em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.clip-dur {
  font-size: 0.65rem;
  opacity: 0.78;
  font-variant-numeric: tabular-nums;
}
.arr-clip .handle {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 10px;
  cursor: ew-resize;
}
.arr-clip .handle::after {
  content: "";
  position: absolute;
  top: 50%;
  width: 2px;
  height: 14px;
  margin-top: -7px;
  border-radius: 2px;
  background: rgba(255, 255, 255, 0.55);
}
.arr-clip .handle.left {
  left: 0;
}
.arr-clip .handle.left::after {
  left: 3px;
}
.arr-clip .handle.right {
  right: 0;
}
.arr-clip .handle.right::after {
  right: 3px;
}
.arr-playhead {
  position: absolute;
  top: 26px;
  bottom: 8px;
  width: 1px;
  background: #f3d2cf;
  pointer-events: none;
  z-index: 4;
  box-shadow: 0 0 0 1px rgba(177, 51, 44, 0.35);
}
.arr-playhead::before {
  content: "";
  position: absolute;
  top: -1px;
  left: -5px;
  border-left: 5px solid transparent;
  border-right: 5px solid transparent;
  border-top: 7px solid #f3d2cf;
}
.arrange-hint {
  margin: 0.65rem 0 0;
  font-size: 0.75rem;
  color: var(--mute);
}
.music-panel {
  display: grid;
  gap: 0.75rem;
  padding: 0.9rem 1rem 1rem;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.42);
}
.music-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.music-row button.active {
  box-shadow: inset 0 0 0 2px var(--berry);
}
.music-url {
  flex: 1 1 16rem;
  min-width: 12rem;
}
.music-offset {
  width: 5.5rem;
}
.music-meter {
  flex: 1 1 8rem;
  height: 8px;
  border-radius: 99px;
  background: rgba(20, 40, 32, 0.12);
  overflow: hidden;
}
.music-meter i {
  display: block;
  height: 100%;
  width: 0;
  background: var(--fir);
}
.music-note {
  margin: 0;
  min-height: 1em;
  font-size: 0.82rem;
  color: var(--mute);
}
.align {
  display: grid;
  gap: 0.35rem;
}
.align-bar {
  position: relative;
  height: 28px;
  border-radius: 99px;
  background: rgba(20, 40, 32, 0.08);
  overflow: hidden;
}
.align.bad .align-bar {
  box-shadow: inset 0 0 0 1.5px var(--berry);
}
.align-tick {
  position: absolute;
  top: 4px;
  bottom: 4px;
  width: 1px;
  background: rgba(16, 22, 19, 0.28);
}
.align-mark {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  transform: translateX(-1px);
}
.align-mark::after {
  content: "";
  position: absolute;
  left: -4px;
  width: 10px;
  height: 10px;
  border-radius: 99px;
  border: 1.5px solid #fff;
}
.align-radio {
  background: var(--berry);
}
.align-radio::after {
  top: 2px;
  background: var(--berry);
}
.align-show {
  background: var(--fir);
}
.align-show::after {
  bottom: 2px;
  background: var(--fir);
}
.align-read {
  margin: 0;
  font-size: 0.82rem;
  line-height: 1.35;
  white-space: pre-line;
  color: var(--ink);
}
.align.bad .align-read {
  color: var(--berry);
}
.arrange-scroll.drag-over {
  outline: 2px solid rgba(47, 138, 96, 0.85);
  outline-offset: -3px;
}

.stage {
  display: grid;
  gap: 0.45rem;
  animation: enter 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) 0.18s both;
}

.port {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem 0.7rem;
  border: 1px solid var(--line);
  background: var(--panel);
  backdrop-filter: blur(14px);
  border-radius: 0.7rem;
  padding: 0.4rem 0.65rem;
}
.port-name {
  font-family: "Syne", sans-serif;
  font-weight: 700;
  font-size: 0.95rem;
  letter-spacing: -0.02em;
  min-width: 3.2rem;
}
.port .uni {
  font-size: 0.72rem;
  color: var(--mute);
  font-weight: 600;
  letter-spacing: 0.04em;
}
.swatch {
  width: 1.35rem;
  height: 1.35rem;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: #222;
  flex: 0 0 auto;
}
.port .mini {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  margin: 0;
}
.port .mini input[type="color"] {
  width: 2.4rem;
  height: 1.45rem;
}
.port .mini input[type="number"] {
  width: 4.2rem;
  height: 1.7rem;
  padding: 0 0.45rem;
}

.fields {
  display: grid;
  gap: 0.55rem;
}
.field {
  display: grid;
  grid-template-columns: 4.8rem 1fr;
  gap: 0.65rem;
  align-items: center;
}
label {
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--mute);
}
input[type="color"] {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 2.55rem;
  border: 0;
  padding: 0;
  background: transparent;
  cursor: pointer;
}
input[type="color"]::-webkit-color-swatch-wrapper {
  padding: 0;
}
input[type="color"]::-webkit-color-swatch {
  border: 1px solid var(--line);
  border-radius: 0.45rem;
}
input[type="number"],
input[type="text"],
input[type="range"],
select {
  width: 100%;
  height: 2.55rem;
  border: 1px solid var(--line);
  border-radius: 0.45rem;
  padding: 0 0.75rem;
  background: rgba(255, 255, 255, 0.62);
  font: inherit;
  color: var(--ink);
}
input[type="range"] {
  padding: 0;
  height: 1.6rem;
  background: transparent;
  border: 0;
}

.bar {
  margin-top: 0.7rem;
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  animation: enter 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) 0.24s both;
}
.bar button {
  font: inherit;
  font-weight: 600;
  font-size: 0.82rem;
  border: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.55);
  color: var(--ink);
  border-radius: 999px;
  padding: 0.38rem 0.75rem;
  cursor: pointer;
  transition:
    background 0.2s ease,
    border-color 0.2s ease;
}
.bar button:hover {
  background: #fff;
  transform: translateY(-1px);
}
.bar button.accent {
  background: var(--fir);
  border-color: transparent;
  color: #fff;
}
.bar button.accent:hover {
  background: var(--fir-hot);
}
.bar button.quiet:hover {
  border-color: var(--berry);
  color: var(--berry);
}

.setup {
  margin-top: 1.75rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--line);
  display: grid;
  gap: 0.85rem;
  animation: enter 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) 0.3s both;
}
.setup-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 0.75rem;
}
@media (min-width: 700px) {
  .setup-grid {
    grid-template-columns: 1.1fr 0.9fr 1.2fr 1fr;
  }
}
.setup .field {
  grid-template-columns: 1fr;
  gap: 0.35rem;
}
.note {
  margin: 0;
  font-size: 0.88rem;
  color: var(--mute);
  max-width: 36rem;
}

@keyframes enter {
  from {
    opacity: 0;
    transform: translateY(14px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
@keyframes drift {
  from {
    transform: translate3d(-2%, -1%, 0) scale(1);
  }
  to {
    transform: translate3d(3%, 2%, 0) scale(1.05);
  }
}
@keyframes pulse {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.45;
    transform: scale(0.85);
  }
}
@keyframes breathe {
  0%,
  100% {
    transform: scaleX(1);
    opacity: 0.85;
  }
  50% {
    transform: scaleX(1.04);
    opacity: 1;
  }
}
.broadcast {
  background: radial-gradient(ellipse at left top,#174b43,#0a2325 75%);
  color: #fffaee; border-radius: 22px; margin:1.3rem 0;
  display:grid; grid-template-columns: minmax(0,1fr) 32%; gap:1rem;
  align-items:center; padding:clamp(15px,3vw,32px);
}
.broadcast small {color:#efce88;letter-spacing:.12em;text-transform:uppercase;font-weight:700}
.broadcast h2 {font:600 clamp(1.3rem,3vw,2.2rem)/1.12 "Syne",sans-serif;margin:.55rem 0}
.broadcast p {color:#bbdbcc;margin:.4rem 0;font-size:.93rem}
#lightPreview {width:100%;max-height:215px}
#followRadio {background:#f1cc89;color:#112f2a;border:0;border-radius:22px;padding:.66rem 1rem;font-weight:700;margin-top:.65rem;}
#followRadio[hidden]{display:none}
#recent {margin-top:.8rem;color:#e4eedd;font-size:.83rem}
#recent summary {cursor:pointer}
#recent ol {padding-left:1.15rem;line-height:1.5}
#recent li {margin-bottom:.4rem}
.pill,.music-panel,.music-row,.align,.align-read,.music-url,.broadcast>* {min-width:0;max-width:100%;overflow-wrap:anywhere}
@media(max-width:540px){.broadcast{grid-template-columns:minmax(0,1fr) 31%;gap:.4rem}.wrap{padding:1rem}.music-url{flex-basis:100%}.music-row button{font-size:.84rem}}
#fmListen {
  font:600 .82rem "Public Sans",system-ui,sans-serif;
  border:1px solid var(--fir);
  border-radius:999px;
  background:var(--fir);
  color:white;
  padding:.55rem .9rem;
  cursor:pointer;
}
#fmListen:hover {background:var(--fir-hot)}
#fmListen[aria-pressed="true"] {background:var(--paper);color:var(--fir)}
#fmMonitor {background:rgba(255,255,255,.38);border:1px solid var(--line);border-radius:12px}
#fmMonitor:not([hidden]), #fmMonitor label:not([hidden]) {display:flex;align-items:center;gap:.6rem;flex-wrap:wrap}
#fmMonitor {font-size:.85rem;padding:.55rem .75rem;justify-content:space-between}
#fmMonitor input {accent-color:var(--fir);width:8rem}
.radio-sync {border-top:1px solid var(--line);padding-top:.6rem;font-size:.82rem;overflow-wrap:anywhere}
.radio-sync summary {cursor:pointer;font-weight:700}
.radio-sync p:empty {display:none}
.radio-sync .music-row {margin-top:.6rem;flex-wrap:wrap;gap:.65rem}
.radio-sync [hidden] {display:none}
.radio-sync input {accent-color:var(--fir)}
</style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <h1 class="brand"><span>xmas-led</span></h1>
      <p class="lede">Two strips. Web control and solar dusk→dawn in one place.</p>
    </header>

    <div class="status">
      <span class="pill"><span id="live" class="live"></span><span id="statusText">connecting…</span></span>
      <span class="pill" id="targetMeta">—</span>
      <span class="pill" id="modeMeta">mode · candycane</span>
      <span class="pill" id="schedMeta">schedule · …</span>
      <span class="pill" id="musicMeta">music · off</span>
    </div>

    <section class="broadcast" aria-label="Live light preview">
      <div>
        <small id="showMode">Connecting</small>
        <h2 id="showSong">Light show</h2>
        <p id="showArtist"></p>
        <p id="cueName"></p>
        <p id="beatState"></p>
        <button id="followRadio" type="button" hidden>Follow radio</button>
        <details id="recent"><summary>Recent songs</summary><ol id="rotation"></ol></details>
      </div>
      <canvas id="lightPreview" width="420" height="470" aria-label="Live output for each candy cane"></canvas>
    </section>
    <section class="modes" aria-label="Effect mode">
      <p class="modes-label">Palette</p>
      <div class="mode-groups" id="modeRail"></div>
    </section>

    <section class="arrange" aria-label="Show arrangement">
      <div class="arrange-head">
        <div class="arrange-title">
          <strong>Arrangement</strong>
          <span id="arrMeta">No clips</span>
        </div>
        <div class="arrange-transport">
          <button type="button" class="accent" id="arrPlay" aria-label="Play arrangement">
            <svg width="10" height="12" viewBox="0 0 10 12" aria-hidden="true"><path fill="currentColor" d="M0 0v12l10-6z"/></svg>
            Play
          </button>
          <button type="button" id="arrPause" aria-label="Pause arrangement">
            <svg width="10" height="12" viewBox="0 0 10 12" aria-hidden="true"><path fill="currentColor" d="M0 0h3v12H0zm7 0h3v12H7z"/></svg>
            Pause
          </button>
          <button type="button" id="arrStop" aria-label="Stop arrangement">
            <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path fill="currentColor" d="M0 0h10v10H0z"/></svg>
            Stop
          </button>
          <label class="loop-toggle"><input type="checkbox" id="arrLoop" checked /> Loop</label>
          <button type="button" id="musicHold">Music</button>
        </div>
        <div class="arrange-clock" id="arrClock">0:00<small>of 0:00</small></div>
      </div>
      <div class="arrange-scroll" id="arrScroll">
        <div class="arrange-track" id="arrTrack">
          <div class="arrange-ruler" id="arrRuler"></div>
          <div class="arrange-lanes" id="arrLanes"></div>
          <div class="arr-playhead" id="arrPlayhead"></div>
        </div>
      </div>
      <p class="arrange-hint">Each lane drives one universe. Drop a chip on that lane. Drag a clip up or down to move it between universes.</p>
    </section>

    <section class="music-panel" aria-label="Radio">
      <div class="music-row">
        <strong id="radioName">Radio</strong>
        <button type="button" id="fmListen" hidden aria-pressed="false">▶ Listen live</button>
        <button type="button" data-music-mode="reactive">Reactive</button>
        <button type="button" data-music-mode="ambient">Ambient</button>
        <button type="button" data-music-mode="choreographed">Choreographed</button>
        <button type="button" data-music-mode="off">Off</button>
      </div>
      <div id="fmMonitor" hidden>
        <audio id="fmAudio" preload="none"></audio>
        <span id="fmMessage" role="status"></span>
        <label>Volume <input type="range" min="0" max="100" value="65" id="fmVolume" /></label>
      </div>
      <div class="music-row">
        <input class="music-url" id="musicUrl" type="url" spellcheck="false"
          value="" aria-label="Stream URL" />
        <button type="button" id="musicUse">Use stream</button>
        <label class="mini" for="musicOffset">Offset
          <input class="music-offset" id="musicOffset" type="number" min="-120" max="120" step="0.1" value="0" />
        </label>
        <button type="button" id="musicOffsetApply">Apply offset</button>
      </div>
      <div class="music-row">
        <span id="musicLevelLabel">level</span>
        <span class="music-meter" aria-hidden="true"><i id="musicLevel"></i></span>
        <span id="musicDetail">idle</span>
      </div>
      <div class="align" id="align">
        <div class="align-bar" id="alignBar" aria-hidden="true">
          <div id="alignTicks"></div>
          <i class="align-mark align-radio" id="alignRadio"></i>
          <i class="align-mark align-show" id="alignShow"></i>
        </div>
        <p class="align-read" id="alignRead">idle</p>
      </div>
      <p class="music-note" id="musicNote"></p>
      <details class="radio-sync">
        <summary>Radio synchronization · <span id="radioClock">Internet stream</span></summary>
        <div class="music-row">
          <strong id="radioInput"></strong>
          <label><input type="checkbox" id="radioEnabled" /> Use receiver timing</label>
        </div>
        <p id="radioStats"></p>
        <div class="music-row" id="radioSchedule">
          <label><input type="checkbox" id="radioStart" /> Calibrate on start</label>
          <label><input type="checkbox" id="radioPeriodic" /> <span id="radioInterval"></span></label>
        </div>
        <div class="music-row">
          <button type="button" id="radioTest">Test receiver</button>
          <button type="button" id="radioRun">Calibrate now</button>
          <button type="button" id="radioFind">Find inputs</button>
        </div>
        <p id="radioStatus" role="status"></p>
        <p id="radioDevices"></p>
      </details>
    </section>

    <section class="stage">
      <div class="port">
        <span class="swatch" id="beam1"></span>
        <span class="port-name">Port 1</span>
        <span class="uni">U<span id="uniLabel1">0</span></span>
        <label class="mini" for="color1">Tint <input type="color" id="color1" value="#b4281c" /></label>
        <label class="mini" for="uni1">Universe <input type="number" id="uni1" min="0" max="32767" value="0" /></label>
        <label class="mini" for="px1">Pixels <input type="number" id="px1" min="1" max="170" value="150" /></label>
      </div>
      <div class="port">
        <span class="swatch" id="beam2"></span>
        <span class="port-name">Port 2</span>
        <span class="uni">U<span id="uniLabel2">1</span></span>
        <label class="mini" for="color2">Tint <input type="color" id="color2" value="#145a37" /></label>
        <label class="mini" for="uni2">Universe <input type="number" id="uni2" min="0" max="32767" value="1" /></label>
        <label class="mini" for="px2">Pixels <input type="number" id="px2" min="1" max="170" value="150" /></label>
      </div>
    </section>

    <div class="bar">
      <button type="button" class="accent" id="btnWhite">Both white</button>
      <button type="button" id="btnIdentify">Identify</button>
      <button type="button" class="quiet" id="btnOff">Blackout</button>
      <button type="button" id="btnSchedule">Solar schedule on</button>
      <button type="button" class="quiet" id="btnForce">Force on</button>
    </div>

    <section class="setup">
      <p class="note">Solar schedule blacks the strips out after dawn (and before dusk) unless you force on. Candy cane is red/white bands for a PVC helix. Set physical color order on WLED for any redirected strip.</p>
      <div class="setup-grid">
        <div class="field">
          <label for="order">DMXking color order</label>
          <select id="order">
            <option value="RGB">RGB</option>
            <option value="GRB" selected>GRB</option>
            <option value="BRG">BRG</option>
            <option value="GBR">GBR</option>
            <option value="BGR">BGR</option>
            <option value="RBG">RBG</option>
          </select>
        </div>
        <div class="field">
          <label for="speed">Speed <span id="speedVal">0.8</span></label>
          <input type="range" id="speed" min="0.2" max="2.5" step="0.1" value="0.8" />
        </div>
        <div class="field">
          <label for="ip">DMXking IP</label>
          <input type="text" id="ip" value="192.168.1.50" />
        </div>
      </div>
      <details>
        <summary>Try WLED on a strip</summary>
        <p class="note">In WLED Sync Interfaces, enable Art-Net unicast, Multi RGB, address 1.
          Match the port universe and pixel count. Set WLED to steady black before testing
          so a timeout returns to black. Leave an IP blank for DMXking.
          Changes last until restart.</p>
        <div class="setup-grid">
          <div class="field"><label for="wled1">Port 1 WLED IP</label><input type="text" id="wled1" placeholder="DMXking" /></div>
          <div class="field"><label for="wled2">Port 2 WLED IP</label><input type="text" id="wled2" placeholder="DMXking" /></div>
          <button type="button" id="routeApply">Apply outputs</button>
        </div>
        <p class="note" id="routeStatus" role="status"></p>
      </details>
    </section>
  </div>

<script>
const MODE_META = __MODE_META__;
const MODE_GROUPS = __MODE_GROUPS__;
const MODE_CATEGORY = __MODE_CATEGORY__;
const MODE_LABELS = Object.fromEntries(MODE_META);
const $ = (id) => document.getElementById(id);
const LANE_X = 108; // ruler/playhead offset past the lane labels
const PPS = 8; // pixels per second
const DEFAULT_CLIP = 30; // seconds
const MIN_CLIP = 5; // resize floor (seconds)
let scheduleEnabled = true;
let forceOn = false;
let arrClips = [];
let arrPlaying = false;
let arrLoop = true;
let arrPlayhead = 0;
let arrSelected = null;
let arrSaveTimer = null;
let arrDrag = null;
let arrSuppressPull = false;
let arrSections = [];

function buildModeRail() {
  const root = $("modeRail");
  root.innerHTML = "";
  for (const [group, label, modes] of MODE_GROUPS) {
    const block = document.createElement("div");
    block.className = "mode-group cat-" + group;
    const title = document.createElement("h3");
    title.textContent = label;
    const rail = document.createElement("div");
    rail.className = "mode-rail";
    for (const id of modes) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.mode = id;
      btn.textContent = MODE_LABELS[id] || id;
      btn.draggable = true;
      btn.addEventListener("dragstart", (e) => {
        e.dataTransfer.setData("text/x-mode", id);
        e.dataTransfer.effectAllowed = "copy";
      });
      rail.appendChild(btn);
    }
    block.append(title, rail);
    root.appendChild(block);
  }
}

function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}
function rgbToHex(r, g, b) {
  return "#" + [r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("");
}
function paintBeam(id, hex) {
  $(id).style.background = hex;
}
function setModeUI(mode) {
  document.querySelectorAll("#modeRail button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });
  $("modeMeta").textContent = `mode · ${mode}`;
}
function setScheduleButtons() {
  $("btnSchedule").textContent = scheduleEnabled ? "Solar schedule on" : "Solar schedule off";
  $("btnForce").textContent = forceOn ? "Force on · active" : "Force on";
}
function fmtTime(sec) {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

// Last samples of the two clocks. Each poll stamps them; paintAlign moves
// them forward at 1x so the markers do not sit still between requests.
const align = {
  song: "",
  radioValue: null,
  radioAt: 0,
  radioMoving: false,
  lastStation: null,
  stationJump: null,
  showValue: null,
  showAt: 0,
  showMoving: false,
  sections: [],
  span: 1,
};

function finite(value) {
  if (value == null || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function positive(value) {
  const n = finite(value);
  return n != null && n > 0 ? n : null;
}

function noteAlign(state) {
  const music = state.music || {};
  const arr = state.arrangement || {};
  const song = [music.artist || "", music.title || "", music.score_file || ""].join("|");
  const now = performance.now();
  if (align.song !== song) {
    align.song = song;
    align.radioValue = null;
    align.showValue = null;
    align.lastStation = null;
    align.stationJump = null;
  }
  const station = finite(music.station_elapsed);
  if (station != null) {
    const changed = align.lastStation == null || Math.abs(station - align.lastStation) > 0.05;
    if (changed && align.radioValue != null && align.radioMoving) {
      const predicted = align.radioValue + (now - align.radioAt) / 1000;
      const delta = station - predicted;
      align.stationJump = Math.abs(delta) >= 0.4 ? delta : null;
    }
    if (changed || align.radioValue == null) {
      align.radioValue = station;
      align.radioAt = now;
      align.lastStation = station;
    }
    align.radioMoving = true;
  } else {
    align.radioMoving = false;
  }
  const length = finite(arr.length) || 0;
  const onBreak = !!music.on_break;
  const playhead = finite(arr.playhead);
  const show = onBreak ? length : playhead;
  if (show != null) {
    align.showValue = Math.max(0, show);
    align.showAt = now;
    align.showMoving = !!arr.playing && !onBreak;
  } else {
    align.showMoving = false;
  }
  align.sections = Array.isArray(arr.sections) ? arr.sections : [];
  align.onBreak = onBreak;
  align.score = music.score_file || "";
  align.chart = positive(music.bpm);
  const features = music.features || {};
  align.heard = positive(features.bpm);
  align.confidence = positive(features.bpm_confidence);
  align.span = Math.max(length, align.radioValue || 0, align.showValue || 0, 1);
}

function clockNow(value, at, moving) {
  if (value == null) return null;
  const extra = moving ? (performance.now() - at) / 1000 : 0;
  return value + extra;
}

function driftWords(drift) {
  const mag = Math.abs(drift);
  const shown = mag >= 10 ? mag.toFixed(0) : mag.toFixed(1);
  return (drift >= 0 ? "show ahead " : "show behind ") + shown + "s";
}

function paintAlign() {
  const bar = $("alignBar");
  const read = $("alignRead");
  if (!bar || !read) return;
  const radio = clockNow(align.radioValue, align.radioAt, align.radioMoving);
  const show = clockNow(align.showValue, align.showAt, align.showMoving);
  const span = Math.max(align.span || 1, radio || 0, show || 0, 1);
  const host = $("alignTicks");
  if (host.childElementCount !== align.sections.length) {
    host.replaceChildren();
    align.sections.forEach((sec) => {
      const tick = document.createElement("i");
      tick.className = "align-tick";
      tick.title = sec.label || sec.role || "";
      host.appendChild(tick);
    });
  }
  Array.from(host.children).forEach((tick, index) => {
    const start = Number(align.sections[index] && align.sections[index].start) || 0;
    tick.style.left = Math.max(0, Math.min(1, start / span)) * 100 + "%";
  });
  function place(id, time) {
    const mark = $(id);
    if (time == null) {
      mark.style.display = "none";
      return;
    }
    mark.style.display = "block";
    mark.style.left = Math.max(0, Math.min(1, time / span)) * 100 + "%";
  }
  place("alignRadio", radio);
  place("alignShow", show);
  const drift = radio != null && show != null ? show - radio : null;
  $("align").classList.toggle("bad", drift != null && Math.abs(drift) > 3);
  const clocks = [];
  if (align.onBreak) clocks.push("break");
  if (radio != null) clocks.push("radio " + fmtTime(radio));
  if (show != null) clocks.push("show " + fmtTime(show));
  if (drift != null) clocks.push(driftWords(drift));
  const heard = align.heard != null ? "hear " + Math.round(align.heard) : "hear —";
  const confidence =
    align.heard != null && align.confidence != null ? Math.round(align.confidence * 100) + "%" : "";
  const chart = align.chart != null ? "chart " + Math.round(align.chart) : "chart —";
  const source = align.score || "template";
  const jump =
    align.stationJump == null
      ? ""
      : "station " +
        (align.stationJump >= 0 ? "+" : "−") +
        Math.abs(align.stationJump).toFixed(1) +
        "s";
  const tempo = [heard, confidence, chart, source, jump].filter(Boolean);
  read.textContent = (clocks.join(" · ") || "idle") + "\n" + tempo.join(" · ");
}
function arrLength() {
  return arrClips.reduce((m, c) => Math.max(m, c.start + c.duration), 0);
}
function overlaps(aStart, aDur, bStart, bDur) {
  const aEnd = aStart + aDur;
  const bEnd = bStart + bDur;
  return aStart < bEnd && aEnd > bStart;
}
function fits(start, duration, skipId, port) {
  return !arrClips.some(
    (c) =>
      c.id !== skipId && (c.port || "1") === port && overlaps(start, duration, c.start, c.duration),
  );
}
function portUnderPointer(clientY) {
  const hit = document.elementFromPoint(
    ($("arrScroll").getBoundingClientRect().left || 0) + 140,
    clientY,
  );
  const row = hit && hit.closest ? hit.closest("[data-port]") : null;
  return row ? row.dataset.port : null;
}
function newClipId() {
  return "c" + Math.random().toString(36).slice(2, 9);
}
function scheduleArrSave() {
  clearTimeout(arrSaveTimer);
  arrSaveTimer = setTimeout(() => pushArrangement({}), 180);
}
async function pushArrangement(extraArr = {}) {
  arrSuppressPull = true;
  const body = {
    arrangement: {
      clips: arrClips,
      loop: arrLoop,
      ...extraArr,
    },
  };
  const s = await pushState(body);
  applyArrangementFromServer(s.arrangement || {});
  setTimeout(() => {
    arrSuppressPull = false;
  }, 400);
  return s;
}

async function pushState(extra = {}) {
  const body = {
    target_ip: $("ip").value.trim(),
    color_order: $("order").value,
    speed: Number($("speed").value),
    streaming: true,
    schedule_enabled: scheduleEnabled,
    force_on: forceOn,
    ports: {
      "1": {
        ...hexToRgb($("color1").value),
        universe: Number($("uni1").value),
        pixels: Number($("px1").value),
        enabled: true,
      },
      "2": {
        ...hexToRgb($("color2").value),
        universe: Number($("uni2").value),
        pixels: Number($("px2").value),
        enabled: true,
      },
    },
    ...extra,
  };
  const res = await fetch("/api/state", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

function applyArrangementFromServer(arr) {
  if (arrDrag) return;
  arrClips = Array.isArray(arr.clips) ? arr.clips.map((c) => ({ ...c })) : [];
  arrPlaying = !!arr.playing;
  arrLoop = arr.loop !== false;
  arrPlayhead = Number(arr.playhead || 0);
  arrSections = Array.isArray(arr.sections) ? arr.sections : [];
  $("arrLoop").checked = arrLoop;
  renderTimeline();
}

function renderTimeline() {
  const len = Math.max(arrLength(), 60);
  const width = Math.max(len * PPS + 80, $("arrScroll").clientWidth || 320);
  const track = $("arrTrack");
  track.style.width = width + "px";
  track.style.setProperty("--pps", PPS + "px");

  const ruler = $("arrRuler");
  ruler.innerHTML = "";
  for (let t = 0; t <= len + 1; t += 10) {
    const mark = document.createElement("span");
    mark.textContent = fmtTime(t);
    mark.style.left = LANE_X + t * PPS + "px";
    ruler.appendChild(mark);
  }
  for (const section of arrSections) {
    const mark = document.createElement("span");
    mark.className = "section";
    mark.textContent = section.label || section.role || "";
    mark.style.left = LANE_X + Number(section.start || 0) * PPS + "px";
    ruler.appendChild(mark);
  }

  const lanes = $("arrLanes");
  lanes.innerHTML = "";
  for (const port of ["1", "2"]) {
    const uni = $(`uni${port}`)?.value ?? (port === "1" ? "0" : "1");
    const row = document.createElement("div");
    row.className = "lane-row";
    row.dataset.port = port;
    const label = document.createElement("div");
    label.className = "lane-label";
    label.innerHTML = `<strong>Universe ${uni}</strong>Port ${port}`;
    const lane = document.createElement("div");
    lane.className = "arrange-lane";
    lane.dataset.port = port;
    const mine = arrClips.filter((c) => (c.port || "1") === port);
    if (!mine.length) {
      const empty = document.createElement("div");
      empty.className = "arr-empty";
      empty.textContent = "Drop an effect";
      lane.appendChild(empty);
    }
    for (const clip of mine) {
      const el = document.createElement("div");
      const cat = MODE_CATEGORY[clip.mode] || "classic";
      el.className = "arr-clip cat-" + cat + (clip.id === arrSelected ? " selected" : "");
      el.dataset.id = clip.id;
      el.style.left = clip.start * PPS + "px";
      el.style.width = Math.max(36, clip.duration * PPS) + "px";
      el.title = `${MODE_LABELS[clip.mode] || clip.mode} · universe ${uni}`;

      const body = document.createElement("div");
      body.className = "clip-body";
      const name = document.createElement("span");
      name.className = "clip-name";
      name.textContent = MODE_LABELS[clip.mode] || clip.mode;
      const dur = document.createElement("span");
      dur.className = "clip-dur";
      dur.textContent = fmtTime(clip.duration);
      body.append(name, dur);

      const hl = document.createElement("div");
      hl.className = "handle left";
      const hr = document.createElement("div");
      hr.className = "handle right";
      el.append(hl, body, hr);

      el.addEventListener("pointerdown", (e) => onClipPointerDown(e, clip, "move"));
      hl.addEventListener("pointerdown", (e) => onClipPointerDown(e, clip, "left"));
      hr.addEventListener("pointerdown", (e) => onClipPointerDown(e, clip, "right"));
      el.addEventListener("dblclick", () => {
        arrClips = arrClips.filter((c) => c.id !== clip.id);
        if (arrSelected === clip.id) arrSelected = null;
        renderTimeline();
        scheduleArrSave();
      });
      lane.appendChild(el);
    }
    row.append(label, lane);
    lanes.appendChild(row);
  }

  $("arrPlayhead").style.left = LANE_X + arrPlayhead * PPS + "px";
  const clipLabel = arrClips.find(
    (c) => arrPlayhead >= c.start && arrPlayhead < c.start + c.duration,
  );
  const n = arrClips.length;
  $("arrPlay").classList.toggle("is-live", arrPlaying);
  $("arrMeta").textContent = n
    ? (arrPlaying ? "Playing" : "Ready") +
      (clipLabel ? ` · ${MODE_LABELS[clipLabel.mode] || clipLabel.mode}` : "") +
      ` · ${n} clip${n === 1 ? "" : "s"}`
    : "No clips";
  $("arrClock").innerHTML = `${fmtTime(arrPlayhead)}<small>of ${fmtTime(arrLength())}</small>`;
}

function onClipPointerDown(e, clip, mode) {
  e.preventDefault();
  e.stopPropagation();
  arrSelected = clip.id;
  const origin = { ...clip };
  arrDrag = {
    id: clip.id,
    mode,
    origin: { ...origin, port: origin.port || "1" },
    startX: e.clientX,
  };
  e.currentTarget.setPointerCapture?.(e.pointerId);
  renderTimeline();
}

function onPointerMove(e) {
  if (!arrDrag) return;
  const dx = (e.clientX - arrDrag.startX) / PPS;
  const clip = arrClips.find((c) => c.id === arrDrag.id);
  if (!clip) return;
  let start = arrDrag.origin.start;
  let duration = arrDrag.origin.duration;
  let port = arrDrag.origin.port || "1";
  if (arrDrag.mode === "move") {
    start = Math.max(0, arrDrag.origin.start + dx);
    port = portUnderPointer(e.clientY) || port;
  } else if (arrDrag.mode === "left") {
    const end = arrDrag.origin.start + arrDrag.origin.duration;
    start = Math.min(end - MIN_CLIP, Math.max(0, arrDrag.origin.start + dx));
    duration = end - start;
  } else if (arrDrag.mode === "right") {
    duration = Math.max(MIN_CLIP, arrDrag.origin.duration + dx);
  }
  if (fits(start, duration, clip.id, port)) {
    clip.start = start;
    clip.duration = duration;
    clip.port = port;
    renderTimeline();
  }
}

function onPointerUp() {
  if (!arrDrag) return;
  arrDrag = null;
  renderTimeline();
  scheduleArrSave();
}

function dropModeAt(mode, clientX, clientY) {
  const scroll = $("arrScroll");
  const rect = scroll.getBoundingClientRect();
  const x = clientX - rect.left + scroll.scrollLeft - LANE_X;
  let start = Math.max(0, x / PPS);
  const port = portUnderPointer(clientY) || "1";
  let duration = DEFAULT_CLIP;
  if (!fits(start, duration, null, port)) {
    const ordered = arrClips
      .filter((c) => (c.port || "1") === port)
      .sort((a, b) => a.start - b.start);
    for (const c of ordered) {
      if (overlaps(start, duration, c.start, c.duration)) {
        start = c.start + c.duration;
      }
    }
    if (!fits(start, duration, null, port)) return;
  }
  arrClips.push({
    id: newClipId(),
    mode,
    port,
    start,
    duration,
  });
  arrClips.sort((a, b) => a.start - b.start);
  arrSelected = arrClips[arrClips.length - 1].id;
  renderTimeline();
  scheduleArrSave();
}

let routingEdited = false;
for (const id of ["wled1", "wled2"]) {
  $(id).oninput = () => {
    routingEdited = true;
    $("routeStatus").textContent = "Changes pending";
  };
}
$("routeApply").onclick = async () => {
  const button = $("routeApply");
  button.disabled = true;
  try {
    const ports = {};
    for (const id of ["1", "2"]) ports[id] = {wled_ip: $(`wled${id}`).value.trim()};
    const res = await fetch("/api/state", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ports})
    });
    if (!res.ok) throw new Error((await res.json()).error);
    routingEdited = false;
    $("routeStatus").textContent = "Outputs updated. Check the strips for reception.";
    await pullState();
  } catch (e) {
    $("routeStatus").textContent = e.message;
  } finally {
    button.disabled = false;
  }
};

async function pullState() {
  if (arrSuppressPull || arrDrag) return null;
  const res = await fetch("/api/state");
  const s = await res.json();
  $("ip").value = s.target_ip;
  $("order").value = s.color_order;
  $("speed").value = s.speed ?? 1;
  $("speedVal").textContent = Number(s.speed ?? 1).toFixed(1);
  setModeUI(s.mode || "candycane");
  scheduleEnabled = !!s.schedule_enabled;
  forceOn = !!s.force_on;
  setScheduleButtons();
  const pxParts = [];
  for (const [id, p] of Object.entries(s.ports)) {
    const hex = rgbToHex(p.r, p.g, p.b);
    $(`color${id}`).value = hex;
    $(`uni${id}`).value = p.universe;
    $(`uniLabel${id}`).textContent = p.universe;
    const px = p.pixels ?? s.pixels ?? 150;
    $(`px${id}`).value = px;
    if (!routingEdited) $(`wled${id}`).value = p.wled_ip || "";
    const destination = p.wled_ip ? `WLED ${p.wled_ip} RGB` : `${s.target_ip} ${s.color_order}`;
    pxParts.push(`P${id} ${px}px → ${destination}`);
    paintBeam(`beam${id}`, hex);
  }
  $("targetMeta").textContent = pxParts.join(" · ");
  const gated = s.schedule_enabled && !s.force_on && !s.schedule_active;
  if (!s.streaming) {
    $("statusText").textContent = "paused";
  } else if (gated) {
    $("statusText").textContent = "solar off (daytime)";
  } else if (s.last_send_ok) {
    const show = s.arrangement && s.arrangement.playing ? " · show" : "";
    $("statusText").textContent = (s.force_on ? "Art-Net live · forced" : "Art-Net live") + show;
  } else {
    $("statusText").textContent = `send error: ${s.last_error || "?"}`;
  }
  $("live").classList.toggle("bad", !s.last_send_ok || !s.streaming || gated);
  if (s.force_on) {
    $("schedMeta").textContent = "schedule · forced on";
  } else if (!s.schedule_enabled) {
    $("schedMeta").textContent = "schedule · disabled";
  } else {
    $("schedMeta").textContent = s.schedule_active
      ? `on until ${s.schedule_off || "?"}`
      : `off until ${s.schedule_on || "?"}`;
  }
  const music = s.music || {};
  const radio = s.radio;
  const fm = music.fm_timing;
  const receiver = !["stream","manual"].includes(radio.provider);
  const clockLabel = radio.rds_title && !fm && music.track_id.startsWith("rds-") ? "FM RDS · estimated start" : !fm ? "Internet stream" : fm.manual_seconds != null ? "Manual offset" : "FM broadcast";
  $("radioName").textContent = radio.name;
  $("fmListen").hidden = !radio.listen;
  const broadcast = radio.checking_hd ? "Checking HD1…" :
    radio.broadcast || (radio.prefer_hd ? "HD1 preferred" : "Analog FM");
  if ($("fmAudio").hasAttribute("src")) {
    $("fmMessage").textContent = radio.checking_hd ? broadcast :
      ($("fmAudio").readyState >= 2 ? "Live · " + broadcast : "Connecting to the FM receiver…");
  }
  $("radioClock").textContent = clockLabel;
  $("radioInput").textContent = radio.input + (radio.frequency_mhz ? " · " + radio.frequency_mhz + " MHz" : "")
    + (radio.listen ? " · " + broadcast : "");
  $("radioEnabled").disabled = radio.provider === "stream";
  $("radioEnabled").checked = radio.enabled;
  $("radioStart").checked = radio.calibrate_on_start;
  $("radioPeriodic").checked = radio.periodic;
  $("radioInterval").textContent = radio.listen && radio.interval_minutes === 1
    ? "Continuous calibration" : "Every " + radio.interval_minutes + " min";
  $("radioSchedule").hidden = !receiver;
  $("radioFind").disabled = radio.busy;
  $("radioTest").disabled = $("radioRun").disabled = !receiver || radio.busy;
  $("radioTest").textContent = radio.provider==="remote" ? "Test connection" : "Test receiver";
  $("radioRun").textContent = radio.provider==="remote" && !radio.trigger ? "Refresh timing" : "Calibrate now";
  $("radioStatus").textContent = radio.status + (!radio.rds ? "" :
    radio.rds_title ? " · Title from FM RDS" : radio.rds.locked ? " · RDS signal" : " · Waiting for RDS");
  $("radioDevices").textContent = radio.devices.join(" · ");
  $("radioStats").textContent = !fm ? (radio.provider==="stream" ? "Choose a receiver in config.json to enable calibration." : "No correction applied") :
    fm.manual_seconds != null ? "Correction " + fm.manual_seconds + " s" :
    ["Stream lag " + fm.stream_delay_seconds.toFixed(2) + " s",
      fm.fm_clock_offset_seconds != null && "History correction " + fm.fm_clock_offset_seconds.toFixed(2) + " s",
      "Correlation " + fm.confidence.toFixed(3), fm.sections && fm.sections + "/3 sections",
      Math.max(0,Math.floor(Date.now()/1000 - fm.measured_at)) + " s ago"].filter(Boolean).join(" · ");
  if (!$("musicUrl").dataset.initialized) {
    $("musicUrl").value = radio.url;
    $("musicUrl").dataset.initialized = "1";
  }
  const song = music.title
    ? music.artist
      ? music.artist + " — " + music.title
      : music.title
    : music.source_kind === "stream"
      ? radio.name
      : "idle";
  const who = music.on_break ? "break" : song;
  const heard = music.features && music.features.bpm ? Math.round(Number(music.features.bpm)) : 0;
  const chart = music.bpm ? Math.round(Number(music.bpm)) : 0;
  const bpm = heard
    ? " · hear " + heard + (chart && chart !== heard ? " / " + chart : "") + " bpm"
    : chart
      ? " · " + chart + " bpm"
      : "";
  following = music.autonomous && !music.manual_hold && music.source_kind==="stream";
  $("showMode").textContent = music.manual_hold ? "Manual hold" : music.on_break && following ? "Station break" : music.operating_mode + (following ? " · " + clockLabel : "");
  $("showSong").textContent = following ? (music.on_break ? "Intermission" : music.title || "Tuning in…") : "Radio paused";
  $("showArtist").textContent = following && !music.on_break ? (music.artist || "") + (radio.rds_title ? " · FM RDS" : "") : "";
  $("followRadio").hidden = !!following && music.operating_mode==="choreographed";
  $("musicMeta").textContent = "music · " + music.operating_mode + (following ? bpm : "");
  document.querySelectorAll("[data-music-mode]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.musicMode === (music.operating_mode || "off"));
  });
  const url = $("musicUrl");
  if (
    url &&
    document.activeElement !== url &&
    music.source_kind === "stream" &&
    music.source_label
  ) {
    url.value = music.source_label;
  }
  const offset = $("musicOffset");
  const syncOffset = music.clock ? music.clock.sync_offset : 0;
  if (offset && document.activeElement !== offset) offset.value = String(syncOffset ?? 0);
  const rms = music.features && music.features.rms != null ? Number(music.features.rms) : 0;
  const bar = $("musicLevel");
  if (bar) bar.style.width = Math.max(0, Math.min(100, rms * 100)) + "%";
  const elapsed = music.station_elapsed;
  const elapsedText =
    elapsed == null || Number.isNaN(Number(elapsed))
      ? ""
      : " · station " + fmtTime(Number(elapsed));
  const prepared = music.score_file
    ? " · score " + music.score_file
    : music.prepared_id
      ? " · show ready"
      : "";
  const activity = music.features
    ? music.features.silence
      ? " · silence"
      : music.features.speech
        ? " · speech"
        : ""
    : "";
  $("musicDetail").textContent =
    music.manual_hold ? "Manual hold · tap Follow radio to rejoin" : (music.on_break ? "Station break" : who + elapsedText + prepared + activity);
  $("musicNote").textContent = music.meta_error || music.error || "";
  const hold = $("musicHold");
  if (hold) {
    if (music.autonomous && !music.manual_hold) {
      hold.textContent = "Manual";
    } else if (music.recording_id) {
      hold.textContent = "Resume show";
    } else {
      hold.textContent = "Music";
    }
  }
  if (s.arrangement) applyArrangementFromServer(s.arrangement);
  noteAlign(s);
  return s;
}

let following=false;
function allowManual(){
  return !following || confirm("Pause automatic music and take manual control?");
}
async function previewLights(){
  try{
    if(document.hidden)return;
    const res=await fetch("/api/preview");
    if(!res.ok) throw Error();
    const data=await res.json();
    const canvas=$("lightPreview"), ctx=canvas.getContext("2d");
    ctx.clearRect(0,0,420,470);
    data.frames.forEach((line,index)=>{
      const n=line.length/6;
      for(let i=0;i<n;i++){
        const p=i/Math.max(1,n-1), a=Math.max(0,(p-.7)/.3)*Math.PI;
        const x=210+(index?1:-1)*(62+58*(1-Math.cos(a)));
        const y=435-Math.min(1,p/.7)*330-58*Math.sin(a);
        const channels = [0,2,4].map(k=>Math.round(Math.sqrt(parseInt(line.slice(i*6+k,i*6+k+2),16)/255)*255));
        ctx.fillStyle="rgb("+channels.join(",")+")";
        ctx.globalAlpha=.2;ctx.beginPath();ctx.arc(x,y,8,0,Math.PI*2);ctx.fill();
        ctx.globalAlpha=1;ctx.beginPath();ctx.arc(x,y,2.8,0,Math.PI*2);ctx.fill();
      }
    });
    $("cueName").textContent=data.label+(data.brightness==null?"":" · "+data.brightness+"% peak RGB");
    $("beatState").textContent=following && data.label!=="Station break" ? (data.locked?"Live beat":"Score timing") : "";
  }catch{$("cueName").textContent="Preview disconnected";}
  finally{setTimeout(previewLights,document.hidden?1500:120);}
}
function bind() {
  $("followRadio").onclick=()=>postMusic({action:"listen"});
  $("recent").ontoggle=async()=>{
    if(!$("recent").open)return;
    const data=await (await fetch("/api/rotation")).json();
    $("rotation").replaceChildren(...data.plays.slice(0,12).map(r=>{
      const el=document.createElement("li");
      el.textContent=r.artist+" — "+r.title+" · "+r.status+(r.bpm?" · "+Math.round(r.bpm)+" BPM":"");
      return el;
    }));
  };
  buildModeRail();
  document.querySelectorAll("#modeRail button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if(!allowManual())return;
      setModeUI(btn.dataset.mode);
      await pushState({ mode: btn.dataset.mode });
      await pullState();
    });
  });

  ["color1", "color2", "uni1", "uni2", "px1", "px2", "order", "ip", "speed"].forEach((id) => {
    $(id).addEventListener("input", async () => {
      if (id === "speed") $("speedVal").textContent = Number($("speed").value).toFixed(1);
      paintBeam("beam1", $("color1").value);
      paintBeam("beam2", $("color2").value);
      $("uniLabel1").textContent = $("uni1").value;
      $("uniLabel2").textContent = $("uni2").value;
      await pushState();
    });
  });

  $("btnOff").onclick = async () => {
    setModeUI("solid");
    $("color1").value = "#000000";
    $("color2").value = "#000000";
    paintBeam("beam1", "#000000");
    paintBeam("beam2", "#000000");
    await pushState({ mode: "solid", hard_blackout: true });
    await pullState();
  };
  $("btnWhite").onclick = async () => {
    if(!allowManual())return;
    setModeUI("solid");
    $("color1").value = "#ffffff";
    $("color2").value = "#ffffff";
    paintBeam("beam1", "#ffffff");
    paintBeam("beam2", "#ffffff");
    await pushState({ mode: "solid" });
    await pullState();
  };
  $("btnIdentify").onclick = async () => {
    if(!allowManual())return;
    setModeUI("solid");
    $("color1").value = "#ff0000";
    $("color2").value = "#00ff00";
    paintBeam("beam1", "#ff0000");
    paintBeam("beam2", "#00ff00");
    await pushState({ mode: "solid" });
    await pullState();
  };
  $("btnSchedule").onclick = async () => {
    scheduleEnabled = !scheduleEnabled;
    if (scheduleEnabled) forceOn = false;
    setScheduleButtons();
    await pushState({ schedule_enabled: scheduleEnabled, force_on: forceOn });
    await pullState();
  };
  $("btnForce").onclick = async () => {
    forceOn = !forceOn;
    if (forceOn) scheduleEnabled = true;
    setScheduleButtons();
    await pushState({ force_on: forceOn, schedule_enabled: scheduleEnabled, streaming: true });
    await pullState();
  };

  const scroll = $("arrScroll");
  scroll.addEventListener("dragover", (e) => {
    e.preventDefault();
    scroll.classList.add("drag-over");
  });
  scroll.addEventListener("dragleave", () => scroll.classList.remove("drag-over"));
  scroll.addEventListener("drop", (e) => {
    e.preventDefault();
    scroll.classList.remove("drag-over");
    const mode = e.dataTransfer.getData("text/x-mode");
    if (mode) dropModeAt(mode, e.clientX, e.clientY);
  });

  window.addEventListener("pointermove", onPointerMove);
  window.addEventListener("pointerup", onPointerUp);
  window.addEventListener("pointercancel", onPointerUp);
  window.addEventListener("keydown", (e) => {
    if (e.key !== "Delete" && e.key !== "Backspace") return;
    if (!arrSelected) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    e.preventDefault();
    arrClips = arrClips.filter((c) => c.id !== arrSelected);
    arrSelected = null;
    renderTimeline();
    scheduleArrSave();
  });

  $("arrPlay").onclick = async () => {
    await pushArrangement({ action: "play", clips: arrClips, loop: arrLoop });
  };
  $("arrPause").onclick = async () => {
    await pushArrangement({ action: "pause", clips: arrClips, loop: arrLoop });
  };
  $("arrStop").onclick = async () => {
    await pushArrangement({ action: "stop", clips: arrClips, loop: arrLoop });
  };
  $("arrLoop").onchange = async () => {
    arrLoop = $("arrLoop").checked;
    await pushArrangement({ loop: arrLoop, clips: arrClips });
  };
  $("musicHold").onclick = async () => {
    const label = $("musicHold").textContent;
    if(label==="Manual" && !allowManual())return;
    const action = label === "Manual" ? "manual" : label === "Resume show" ? "release" : "listen";
    const body = { action };
    if (action === "listen") body.url = $("musicUrl").value.trim();
    await postMusic(body);
  };
  document.querySelectorAll("[data-music-mode]").forEach((btn) => {
    btn.onclick = async () => {
      await postMusic({ action: "set_mode", mode: btn.dataset.musicMode });
    };
  });
  $("musicUse").onclick = async () => {
    const url = $("musicUrl").value.trim();
    await postMusic({ action: "set_source", kind: "stream", url, label: url });
  };
  const fmAudio = $("fmAudio");
  function stopListening(message = "") {
    $("fmListen").setAttribute("aria-pressed", "false");
    $("fmListen").textContent = "▶ Listen live";
    $("fmMessage").textContent = message;
    $("fmMonitor").hidden = !message;
    $("fmVolume").parentElement.hidden = true;
    fmAudio.removeAttribute("src");
    fmAudio.load();
  }
  $("fmVolume").oninput = () => { fmAudio.volume = $("fmVolume").value / 100; };
  $("fmListen").onclick = () => {
    if (fmAudio.hasAttribute("src")) return stopListening();
    $("fmListen").setAttribute("aria-pressed", "true");
    $("fmListen").textContent = "■ Stop listening";
    $("fmMonitor").hidden = false;
    $("fmVolume").parentElement.hidden = false;
    $("fmMessage").textContent = "Connecting to the FM receiver…";
    fmAudio.volume = $("fmVolume").value / 100;
    fmAudio.src = "/api/radio/live.mp3";
    fmAudio.play().catch(error => {
      if (error.name !== "AbortError" && fmAudio.hasAttribute("src"))
        stopListening("FM unavailable. Try again.");
    });
  };
  fmAudio.onended = fmAudio.onerror = () => {
    if (fmAudio.hasAttribute("src")) stopListening("FM disconnected. Try again.");
  };
  fmAudio.onpause = () => {
    if (fmAudio.paused && fmAudio.hasAttribute("src")) stopListening();
  };
  window.addEventListener("pagehide", () => stopListening());

  async function radioCommand(action, value) {
    try {
      const response = await fetch("/api/radio",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,value})});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      $("radioStatus").textContent = data.status;
    } catch (error) { $("radioStatus").textContent = error.message; }
  }
  $("radioFind").onclick = () => radioCommand("discover");
  $("radioTest").onclick = () => radioCommand("test");
  $("radioRun").onclick = () => radioCommand("calibrate");
  $("radioEnabled").onchange = e => radioCommand("enabled",e.target.checked);
  $("radioStart").onchange = e => radioCommand("calibrate_on_start",e.target.checked);
  $("radioPeriodic").onchange = e => radioCommand("periodic",e.target.checked);
  $("musicOffsetApply").onclick = async () => {
    await postMusic({ action: "set_offset", seconds: Number($("musicOffset").value) });
  };
}

async function postMusic(music) {
  const res = await fetch("/api/state", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ music }),
  });
  let payload = {};
  try {
    payload = await res.json();
  } catch {
    payload = {};
  }
  if (!res.ok) {
    $("musicNote").textContent = payload.error || "music request failed";
    return;
  }
  await pullState();
}

bind();
previewLights();
pullState();
setInterval(pullState, 1000);
(function alignLoop() {
  paintAlign();
  requestAnimationFrame(alignLoop);
})();
window.addEventListener("resize", renderTimeline);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        if getattr(self, "path", None) != "/api/preview":
            print(f"[http] {self.address_string()} {fmt % args}")

    def _json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _html(self, page: str) -> None:
        data = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            page = HTML.replace(
                "__MODE_META__",
                json.dumps([[m, label] for m, label in MODE_META]),
            )
            page = page.replace(
                "__MODE_GROUPS__",
                json.dumps([[gid, label, list(modes)] for gid, label, modes in MODE_GROUPS]),
            )
            page = page.replace("__MODE_CATEGORY__", json.dumps(MODE_CATEGORY))
            self._html(page)
            return
        if path == "/api/radio/live.mp3":
            if not _radio.live:
                self.send_error(404)
                return
            with contextlib.closing(_radio.live.mp3()) as stream:
                try:
                    first = next(stream)
                except (OSError, RuntimeError, StopIteration, ImportError):
                    self.send_error(503, "FM audio unavailable")
                    return
                self.connection.settimeout(5)
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                with contextlib.suppress(OSError):
                    self.wfile.write(first)
                    for packet in stream:
                        self.wfile.write(packet)
            return
        if path == "/api/preview":
            self._json(200, _preview)
            return
        if path == "/api/rotation":
            self._json(200, {"plays": _rotation.recent(), "learning": _learn})
            return
        if path == "/api/state":
            with _state_lock:
                snap = _snapshot_locked()
            self._json(200, snap)
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/radio":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < size <= 512:
                    raise ValueError("Expected a small JSON command")
                cmd = json.loads(self.rfile.read(size))
                if not isinstance(cmd, dict):
                    raise ValueError("Expected a command")
                _radio.command(cmd)
                _station_wakeup.set()
            except (TypeError, ValueError) as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(202, _radio.public())
            return
        if path == "/api/choreography":
            if self.headers.get_content_type() != "application/json":
                self._json(415, {"error": "JSON required"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    raise ValueError("Request must be 1 to 65536 bytes")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Expected an object")
                result = author(body.get("action"), body, _MIDI_LIBRARY, _SHOW_CATALOG)
            except (ValueError, TypeError, OverflowError) as exc:
                self._json(400, {"error": str(exc)})
                return
            except OSError:
                self._json(500, {"error": "Could not access MIDI or show catalog"})
                return
            self._json(200, result)
            return
        if path != "/api/state":
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "bad json"})
            return

        music_body = body.get("music") if isinstance(body.get("music"), dict) else None
        music_action = str(music_body.get("action") or "") if music_body else ""
        if music_action == "activate" and music_body is not None:
            try:
                prepare_activation(music_body, MODES)
            except MusicError as exc:
                self._json(400, {"error": str(exc)})
                return
        if music_action == "listen" and not music_body.get("url"):
            music_body["url"] = _profile.stream
        preserve_music = music_action in {
            "activate",
            "release",
            "seek",
            "set_offset",
            "set_features",
            "set_mode",
            "set_source",
            "listen",
        }
        follow_path = ""
        stream_url = ""
        seek_to: float | None = None
        stop_follow = False
        with _state_lock:
            updates = body.get("ports")
            if isinstance(updates, dict):
                try:
                    for change in updates.values():
                        if isinstance(change, dict) and "wled_ip" in change:
                            change["wled_ip"] = wled_address(change["wled_ip"])
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
            if "target_ip" in body:
                _state["target_ip"] = str(body["target_ip"])
            if "pixels" in body:
                _state["pixels"] = max(1, min(170, int(body["pixels"])))
            if "color_order" in body:
                _state["color_order"] = str(body["color_order"]).upper()
            if "mode" in body:
                mode = str(body["mode"]).lower()
                if MODE_CATEGORY.get(mode) == "porch" and mode != _state["mode"]:
                    _fx["t0"] = time.perf_counter()
                if mode in MODES:
                    _state["mode"] = mode
                    # A palette click takes manual control. Play/save and music
                    # activation in the same body keep the timeline running.
                    arr_in_body = "arrangement" in body or "arrangement_action" in body
                    taking_control = _state["arrangement"].get("playing") or _state["music"].get(
                        "autonomous"
                    )
                    if not preserve_music and not arr_in_body and taking_control:
                        note_manual_control(
                            _state["music"], _state["arrangement"], time.perf_counter()
                        )
            if "speed" in body:
                _state["speed"] = max(0.1, min(3.0, float(body["speed"])))
            if "streaming" in body:
                _state["streaming"] = bool(body["streaming"])
            if "schedule_enabled" in body:
                _state["schedule_enabled"] = bool(body["schedule_enabled"])
            if "force_on" in body:
                _state["force_on"] = bool(body["force_on"])
            if body.get("hard_blackout"):
                # ~1s of black on unused universes 0–3 (LeDMX holds last frame otherwise)
                _fx["hard_blackout_frames"] = max(_fx["hard_blackout_frames"], REFRESH_HZ)
                note_manual_control(_state["music"], _state["arrangement"], time.perf_counter())
                stop_follow = True
            if "ports" in body and isinstance(body["ports"], dict):
                for key, val in body["ports"].items():
                    if key not in _state["ports"] or not isinstance(val, dict):
                        continue
                    port = _state["ports"][key]
                    for field in ("universe", "r", "g", "b", "pixels"):
                        if field in val:
                            port[field] = int(val[field])
                    if "wled_ip" in val:
                        port["wled_ip"] = val["wled_ip"]
                    if "enabled" in val:
                        port["enabled"] = bool(val["enabled"])
                    port["r"] = max(0, min(255, port["r"]))
                    port["g"] = max(0, min(255, port["g"]))
                    port["b"] = max(0, min(255, port["b"]))
                    if "pixels" in port:
                        port["pixels"] = max(1, min(170, int(port["pixels"])))
            if "arrangement" in body or "arrangement_action" in body:
                _apply_arrangement_body(body)
            if music_body is not None:
                try:
                    apply_music_action(
                        _state["arrangement"],
                        _state["music"],
                        music_body,
                        time.perf_counter(),
                        MODES,
                    )
                except MusicError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                if not _sync_active():
                    _state["music"]["fm_timing"] = None
                if music_action == "activate":
                    candidate = str(_state["music"].get("follow_path") or "")
                    if candidate and Path(candidate).is_file():
                        follow_path = candidate
                        seek_to = float(_state["arrangement"].get("offset") or 0.0)
                        _state["arrangement"]["clock"]["follow"] = "measured"
                elif music_action == "seek":
                    seek_to = _state["music"].get("seek_request")
                elif music_action in ("set_source", "listen") or (
                    _state["music"].get("source_kind") == "stream"
                    and (
                        music_action == "release"
                        or (
                            music_action == "set_mode" and music_body.get("mode") == "choreographed"
                        )
                    )
                ):
                    kind = str(_state["music"].get("source_kind") or "")
                    if kind == "stream" and _state["music"].get("autonomous"):
                        _state["music"].update(
                            station_track="",
                            station_show=False,
                            on_break=False,
                            finished=False,
                            auto_show=True,
                        )
                        pause_transport(_state["arrangement"], time.perf_counter())
                        stream_url = (
                            str(_state["music"].get("source_label") or "") or _profile.stream
                        )
                    else:
                        stop_follow = True
                elif music_action in ("manual",) or (
                    music_action == "set_mode" and str(music_body.get("mode")) in ("manual", "off")
                ):
                    stop_follow = True
            snap = _snapshot_locked()
        if stop_follow:
            FOLLOWER.stop()
        if stream_url:
            FOLLOWER.start_stream(stream_url, _publish_follow)
            _station_wakeup.set()
        elif follow_path:
            FOLLOWER.start_wav(follow_path, _publish_follow, seek=seek_to or None)
        elif seek_to is not None:
            FOLLOWER.seek(float(seek_to))
        self._json(200, snap)


def main() -> None:
    parser = argparse.ArgumentParser(description="xmas-led web UI + solar schedule")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "config.json",
    )
    parser.add_argument("--host", default=HTTP_HOST)
    parser.add_argument("--port", type=int, default=HTTP_PORT)
    args = parser.parse_args()
    load_config(args.config)
    if os.getenv("XMAS_LED_AUTOSTART") == "1":
        apply_music_action(
            _state["arrangement"],
            _state["music"],
            {"action": "listen", "url": _profile.stream},
            time.perf_counter(),
            MODES,
        )
        FOLLOWER.start_stream(_profile.stream, _publish_follow)
        _station_wakeup.set()
    _refresh_schedule()

    stop_output = threading.Event()
    worker = threading.Thread(target=artnet_loop, args=(stop_output,), name="artnet", daemon=True)
    worker.start()
    supervisor = threading.Thread(target=_music_supervisor, name="music", daemon=True)
    supervisor.start()
    titles = threading.Thread(target=_now_playing_poll, name="now-playing", daemon=True)
    titles.start()
    stop_rds = threading.Event()
    if _radio.live and _radio.live.rds:
        threading.Thread(target=_watch_rds, args=(stop_rds,), name="fm-rds", daemon=True).start()
    threading.Thread(target=_watch_fm, name="fm-timing", daemon=True).start()
    threading.Thread(target=_watch_stream_tags, name="station-tags", daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    with _state_lock:
        tip = _state["target_ip"]
        mode = _state["mode"]
        order = _state["color_order"]
        default_px = _state["pixels"]
        ports_snap = {k: dict(v) for k, v in _state["ports"].items()}
    px_desc = " · ".join(f"P{k}={port_pixel_count(p, default_px)}" for k, p in ports_snap.items())
    print(f"xmas-led UI  http://{args.host}:{args.port}")
    print(f"Art-Net   -> {tip}:{ARTNET_PORT}  ({px_desc}, order={order}, mode={mode})")
    print(
        f"Solar     lat={_schedule['latitude']} lon={_schedule['longitude']} "
        f"tz={_schedule['timezone']}  on@sunset{_schedule['on_offset_minutes']:+g}m "
        f"off@sunrise{_schedule['off_offset_minutes']:+g}m"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down…")
    finally:
        stop_output.set()
        worker.join()
        stop_rds.set()
        FOLLOWER.stop()
        with _state_lock:
            tip = _state["target_ip"]
            order = _state["color_order"]
            default_px = _state["pixels"]
            ports = {k: dict(v) for k, v in _state["ports"].items()}
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            with sock:
                frames = [[(0, 0, 0)] * port_pixel_count(ports[k], default_px) for k in ("1", "2")]
                send_outputs(sock, ports, frames, tip, order, {})
        except OSError:
            pass
        server.server_close()


if __name__ == "__main__":
    main()
