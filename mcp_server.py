#!/usr/bin/env python3
"""MCP server that controls the xmas-led Art-Net process over its HTTP API.

This is a local stdio server for an agent. It does not use Chrome WebMCP.
Point it at the running show with XMAS_LED_URL or --url.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from typing import Any

from arrangement import normalize_clips
from effects import MODE_CATEGORY, MODE_LABELS, MODES
from music.choreography import PARTS, SWEEPS
from music.compile import validate_program
from music.show import MusicError, prepare_activation
from music.stage import LEVELS, MOTIONS
from music.suitability import suitability

DEFAULT_URL = "http://127.0.0.1:8069"
PROTOCOL = "2024-11-05"
TOOL_NAMES = (
    "get_show_state",
    "list_effects",
    "set_effect",
    "set_port",
    "set_stage",
    "control_show",
    "place_clip",
    "remove_clip",
    "get_music_state",
    "validate_arrangement",
    "activate_music_show",
    "set_music_mode",
    "set_sync_offset",
    "inspect_midi",
    "save_choreography",
    "review_rotation",
)


class ShowError(Exception):
    """A tool failed in a way the agent can correct or report."""


class ShowClient:
    def __init__(self, base_url: str, timeout: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get_state(self) -> dict[str, Any]:
        return self._request("GET")

    def post_state(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", body)

    def author(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", {**args, "action": action}, "/api/choreography")

    def _request(
        self, method: str, body: dict[str, Any] | None = None, path: str = "/api/state"
    ) -> dict[str, Any]:
        url = self.base_url + path
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:
                payload = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            with exc:
                detail = exc.read().decode("utf-8", errors="replace")
            raise ShowError(f"show server returned {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise ShowError(f"cannot reach the show at {self.base_url}: {exc.reason}") from exc
        if not isinstance(payload, dict):
            raise ShowError("show server returned a non-object state")
        return payload


def public_show(state: dict[str, Any]) -> dict[str, Any]:
    """Compact state an agent can act on."""
    ports: dict[str, Any] = {}
    for key, port in (state.get("ports") or {}).items():
        if not isinstance(port, dict):
            continue
        r = int(port.get("r", 0))
        g = int(port.get("g", 0))
        b = int(port.get("b", 0))
        ports[str(key)] = {
            "color": f"#{r:02x}{g:02x}{b:02x}",
            "r": r,
            "g": g,
            "b": b,
            "universe": port.get("universe"),
            "pixels": port.get("pixels"),
            "enabled": port.get("enabled", True) is not False,
        }
    arr = state.get("arrangement") if isinstance(state.get("arrangement"), dict) else {}
    clips = []
    for clip in arr.get("clips") or []:
        if not isinstance(clip, dict):
            continue
        clips.append(
            {
                "id": clip.get("id"),
                "mode": clip.get("mode"),
                "port": str(clip.get("port") or "1"),
                "start": clip.get("start"),
                "duration": clip.get("duration"),
            }
        )
    return {
        "mode": state.get("mode"),
        "speed": state.get("speed"),
        "streaming": bool(state.get("streaming")),
        "color_order": state.get("color_order"),
        "schedule_enabled": bool(state.get("schedule_enabled")),
        "force_on": bool(state.get("force_on")),
        "schedule_active": bool(state.get("schedule_active")),
        "schedule_on": state.get("schedule_on") or "",
        "schedule_off": state.get("schedule_off") or "",
        "last_send_ok": bool(state.get("last_send_ok")),
        "last_error": state.get("last_error") or "",
        "target_ip": state.get("target_ip") or "",
        "ports": ports,
        "arrangement": {
            "playing": bool(arr.get("playing")),
            "loop": arr.get("loop", True) is not False,
            "playhead": arr.get("playhead", 0),
            "length": arr.get("length", 0),
            "clip_id": arr.get("clip_id"),
            "clip_mode": arr.get("clip_mode"),
            "clips": clips,
        },
        "music": state.get("music")
        if isinstance(state.get("music"), dict)
        else {"operating_mode": "off", "autonomous": False, "manual_hold": False},
    }


def _port(value: Any) -> str:
    port = str(value)
    if port not in ("1", "2"):
        raise ShowError('port must be "1" or "2"')
    return port


def _color(value: Any) -> dict[str, int]:
    text = str(value).strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in text):
        raise ShowError("color must be #rrggbb")
    number = int(text, 16)
    return {"r": (number >> 16) & 255, "g": (number >> 8) & 255, "b": number & 255}


def _mode(value: Any) -> str:
    mode = str(value).lower()
    if mode not in MODES:
        raise ShowError(f"unknown effect: {mode}")
    return mode


def _overlaps(clips: list[dict[str, Any]], start: float, duration: float, port: str) -> bool:
    end = start + duration
    for clip in clips:
        if str(clip.get("port") or "1") != port:
            continue
        other_start = float(clip["start"])
        other_end = other_start + float(clip["duration"])
        if start < other_end and end > other_start:
            return True
    return False


def list_effects() -> dict[str, Any]:
    return {
        "effects": [
            {
                "id": mode,
                "label": label,
                "category": MODE_CATEGORY.get(mode, "classic"),
                **{
                    key: value
                    for key, value in suitability(mode).items()
                    if key in ("energy", "motion", "symmetry", "roles", "sync")
                },
            }
            for mode, label in MODE_LABELS.items()
        ],
        "layout": {
            "poles": "two helical strips side by side",
            "port_1": "universe 0",
            "port_2": "universe 1",
            "pair_modes": "place the same pair mode on both lanes",
        },
    }


def set_effect(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    mode = args.get("mode")
    speed = args.get("speed")
    if mode is None and speed is None:
        raise ShowError("provide mode, speed, or both")
    body: dict[str, Any] = {}
    if mode is not None:
        body["mode"] = _mode(mode)
    if speed is not None:
        try:
            speed_value = float(speed)
        except (TypeError, ValueError) as exc:
            raise ShowError("speed must be a number") from exc
        if not 0.1 <= speed_value <= 3.0:
            raise ShowError("speed must be between 0.1 and 3")
        body["speed"] = speed_value
    # A mode field pauses arrangement playback on the server. Speed alone does not.
    return {"ok": True, "show": public_show(client.post_state(body))}


def set_port(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    if args.get("color") is None and args.get("universe") is None and args.get("pixels") is None:
        raise ShowError("provide color, universe, or pixels")
    port = _port(args.get("port"))
    patch: dict[str, Any] = {}
    if args.get("color") is not None:
        patch.update(_color(args["color"]))
    if args.get("universe") is not None:
        universe = int(args["universe"])
        if not 0 <= universe <= 32767:
            raise ShowError("universe must be from 0 to 32767")
        patch["universe"] = universe
    if args.get("pixels") is not None:
        pixels = int(args["pixels"])
        if not 1 <= pixels <= 170:
            raise ShowError("pixels must be from 1 to 170")
        patch["pixels"] = pixels
    # No mode field, so this does not pause the arrangement.
    return {"ok": True, "show": public_show(client.post_state({"ports": {port: patch}}))}


def set_stage(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "")
    if action == "identify":
        body: dict[str, Any] = {
            "mode": "solid",
            "ports": {"1": _color("#ff0000"), "2": _color("#00ff00")},
        }
    elif action == "white":
        body = {"mode": "solid", "ports": {"1": _color("#ffffff"), "2": _color("#ffffff")}}
    elif action == "blackout":
        black = _color("#000000")
        body = {"mode": "solid", "hard_blackout": True, "ports": {"1": black, "2": black}}
    elif action == "schedule_on":
        body = {"schedule_enabled": True, "force_on": False}
    elif action == "schedule_off":
        body = {"schedule_enabled": False}
    elif action == "force_on":
        body = {"force_on": True, "schedule_enabled": True, "streaming": True}
    elif action == "force_off":
        body = {"force_on": False}
    else:
        raise ShowError(f"unknown stage action: {action}")
    return {"ok": True, "action": action, "show": public_show(client.post_state(body))}


def control_show(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    action = args.get("action")
    loop = args.get("loop")
    if action is None and loop is None:
        raise ShowError("provide action, loop, or both")
    if action is not None and action not in ("play", "pause", "stop"):
        raise ShowError('action must be "play", "pause", or "stop"')
    if action == "play":
        current = client.get_state()
        clips = (current.get("arrangement") or {}).get("clips") or []
        if not clips:
            raise ShowError("add a clip with place_clip before playing")
    arrangement: dict[str, Any] = {}
    if action is not None:
        arrangement["action"] = action
    if loop is not None:
        arrangement["loop"] = bool(loop)
    return {"ok": True, "show": public_show(client.post_state({"arrangement": arrangement}))}


def place_clip(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    mode = _mode(args.get("mode"))
    port = _port(args.get("port") or "1")
    if args.get("duration") is None:
        duration = 30.0
    else:
        duration = float(args["duration"])
    if duration < 1.0:
        raise ShowError("duration must be at least 1 second")
    state = client.get_state()
    clips = list((state.get("arrangement") or {}).get("clips") or [])
    if args.get("start") is None:
        start = 0.0
        for clip in clips:
            if str(clip.get("port") or "1") == port:
                start = max(start, float(clip["start"]) + float(clip["duration"]))
    else:
        start = float(args["start"])
    if start < 0:
        raise ShowError("start must be >= 0")
    if _overlaps(clips, start, duration, port):
        raise ShowError(f"that time range overlaps another clip on port {port}")
    clip = {
        "id": "c" + uuid.uuid4().hex[:8],
        "mode": mode,
        "port": port,
        "start": start,
        "duration": duration,
    }
    updated = normalize_clips([*clips, clip], allowed_modes=MODES)
    show = public_show(client.post_state({"arrangement": {"clips": updated}}))
    return {"ok": True, "clip": clip, "show": show}


def remove_clip(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    clip_id = str(args.get("id") or "")
    if not clip_id:
        raise ShowError("id is required")
    state = client.get_state()
    clips = list((state.get("arrangement") or {}).get("clips") or [])
    kept = [clip for clip in clips if str(clip.get("id")) != clip_id]
    if len(kept) == len(clips):
        raise ShowError(f"no clip {clip_id}")
    updated = normalize_clips(kept, allowed_modes=MODES)
    return {"ok": True, "show": public_show(client.post_state({"arrangement": {"clips": updated}}))}


def get_music_state(client: ShowClient) -> dict[str, Any]:
    state = client.get_state()
    music = state.get("music") if isinstance(state.get("music"), dict) else {}
    arrangement = state.get("arrangement") if isinstance(state.get("arrangement"), dict) else {}
    return {
        "music": music,
        "playhead": arrangement.get("playhead"),
        "length": arrangement.get("length"),
        "sections": arrangement.get("sections") or [],
        "clock": arrangement.get("clock") or {},
        "events": arrangement.get("events") or [],
        "clip_id": arrangement.get("clip_id"),
        "clip_mode": arrangement.get("clip_mode"),
        "manual_mode": state.get("mode"),
        "streaming": bool(state.get("streaming")),
        "schedule_active": bool(state.get("schedule_active")),
        "force_on": bool(state.get("force_on")),
    }


def validate_arrangement_tool(args: dict[str, Any]) -> dict[str, Any]:
    errors = validate_program(args.get("clips") or [], args.get("events") or [])
    return {"ok": not errors, "errors": errors}


def activate_music_show(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "action": "activate",
        "position": args.get("position", 0),
        "loop": args.get("loop", False),
        "show": args.get("show") if isinstance(args.get("show"), dict) else args,
    }
    try:
        prepare_activation(payload, MODES)
    except MusicError as exc:
        raise ShowError(str(exc)) from exc
    return {"ok": True, "show": public_show(client.post_state({"music": payload}))}


def set_music_mode(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    mode = str(args.get("mode") or "")
    if mode not in ("off", "choreographed", "reactive", "ambient", "manual"):
        raise ShowError("unknown music mode")
    return {
        "ok": True,
        "show": public_show(client.post_state({"music": {"action": "set_mode", "mode": mode}})),
    }


def set_sync_offset(client: ShowClient, args: dict[str, Any]) -> dict[str, Any]:
    try:
        seconds = float(args["seconds"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ShowError("seconds is required") from exc
    if not -120 <= seconds <= 120:
        raise ShowError("sync offset must be from -120 to 120 seconds")
    return {
        "ok": True,
        "show": public_show(
            client.post_state({"music": {"action": "set_offset", "seconds": seconds}})
        ),
    }


def _effect_enum() -> list[str]:
    return list(MODES)


def tool_definitions() -> list[dict[str, Any]]:
    effects = _effect_enum()
    song = {
        "artist": {"type": "string", "minLength": 1},
        "title": {"type": "string", "minLength": 1},
        "duration": {
            "type": "number",
            "minimum": 45,
            "maximum": 600,
            "description": "Recording length in seconds. Defaults to MIDI length.",
        },
    }
    lane = {"type": "string", "enum": sorted(set(effects) - {"alternate"})}
    cue = {
        "type": "object",
        "required": ["beat", "label", "left", "right"],
        "additionalProperties": False,
        "properties": {
            "beat": {
                "type": "integer",
                "minimum": 0,
                "description": "Zero-based inspect_midi beat index.",
            },
            "label": {"type": "string"},
            "at": {
                "type": "number",
                "minimum": 0,
                "description": "Optional exact recording second. Notes stretch between cues.",
            },
            "role": {
                "type": "string",
                "enum": list(LEVELS),
                "description": "Brightness and build envelope.",
            },
            "motion": {
                "type": "string",
                "enum": list(MOTIONS),
                "description": "Beat-synced overlay.",
            },
            "left": lane,
            "right": lane,
            "speed": {"type": "number", "minimum": 0.1, "maximum": 3},
            "colors": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[0-9A-Fa-f]{6}$"},
                "minItems": 2,
                "maxItems": 2,
                "description": "Left and right RGB tints in hex without #.",
            },
            "sweep": {
                "type": "string",
                "enum": list(SWEEPS),
                "description": "Moving gold band every four beats from this cue.",
            },
            "parts": {
                "type": "string",
                "enum": list(PARTS),
                "description": "Together on both poles, split melody left and rhythm right, swap, answer every four beats, or quiet for no notes.",
            },
        },
    }
    return [
        {
            "name": "get_show_state",
            "description": (
                "Read the live candy-cane show from the Art-Net server: manual effect, "
                "speed, both port tints and universes, solar schedule, and the arrangement "
                "playhead and clips. Call this before changing anything."
            ),
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "list_effects",
            "description": (
                "List every effect id the show can play, with its label and category. "
                "Use an id from this list as mode in set_effect or place_clip."
            ),
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "set_effect",
            "description": (
                "Drive both poles from the server's manual effect. Setting mode pauses the "
                "arrangement. Omit mode to change speed only and leave the arrangement running. "
                "Speed 1 is normal."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": effects,
                        "description": "Effect id from list_effects.",
                    },
                    "speed": {
                        "type": "number",
                        "minimum": 0.1,
                        "maximum": 3,
                        "description": "Effect speed. Omit to leave unchanged.",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "set_port",
            "description": (
                "Change one pole's tint, Art-Net universe, or pixel count on the server. "
                "Port 1 is universe 0. Port 2 is universe 1. Does not pause the arrangement."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "port": {"type": "string", "enum": ["1", "2"]},
                    "color": {"type": "string", "description": "Tint as #rrggbb."},
                    "universe": {"type": "integer", "minimum": 0, "maximum": 32767},
                    "pixels": {"type": "integer", "minimum": 1, "maximum": 170},
                },
                "required": ["port"],
                "additionalProperties": False,
            },
        },
        {
            "name": "set_stage",
            "description": (
                "Run a stage command on the server. identify lights port 1 red and port 2 green. "
                "white lights both poles white. blackout turns both poles off and clears leftover "
                "universes. schedule_on and schedule_off toggle the solar dusk-to-dawn gate. "
                "force_on lights the show during daylight; force_off returns to the solar gate. "
                "identify, white, and blackout pause the arrangement."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "identify",
                            "white",
                            "blackout",
                            "schedule_on",
                            "schedule_off",
                            "force_on",
                            "force_off",
                        ],
                    }
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
        {
            "name": "control_show",
            "description": (
                "Play, pause, or stop the arrangement timeline on the server. Each universe lane "
                "keeps its own clips. loop wraps the timeline when it reaches the end. Play needs "
                "at least one clip."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play", "pause", "stop"],
                        "description": "Transport command. Omit to change loop only.",
                    },
                    "loop": {"type": "boolean", "description": "When true, the timeline repeats."},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "place_clip",
            "description": (
                "Add an effect clip on one universe lane and save it to the server. Port 1 is "
                "universe 0. Port 2 is universe 1. Clips on the same port cannot overlap. This "
                "does not start playback."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": effects},
                    "port": {
                        "type": "string",
                        "enum": ["1", "2"],
                        "description": "Lane. Defaults to port 1.",
                    },
                    "start": {
                        "type": "number",
                        "minimum": 0,
                        "description": "Start time in seconds. Omit to place the clip after the last clip on that port.",
                    },
                    "duration": {
                        "type": "number",
                        "minimum": 1,
                        "description": "Length in seconds. Defaults to 30.",
                    },
                },
                "required": ["mode"],
                "additionalProperties": False,
            },
        },
        {
            "name": "remove_clip",
            "description": "Remove one arrangement clip on the server by id. Does not start or stop playback by itself.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "id": {
                        "type": "string",
                        "description": "Clip id from get_show_state or place_clip.",
                    }
                },
                "required": ["id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "get_music_state",
            "description": (
                "Read the musical clock, operating mode, current recording, sections, and "
                "accent events. Use this before changing a music-driven show. High-level "
                "decisions belong here; do not ask for individual frames."
            ),
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "validate_arrangement",
            "description": (
                "Check clips and musical accents before loading them. Reports dropped clips, "
                "unknown modes, and accents packed tightly enough to strobe. Does not change the show."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "clips": {"type": "array"},
                    "events": {"type": "array"},
                },
                "required": ["clips"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "activate_music_show",
            "description": (
                "Validate a compiled show or an analysis document and load it on the server. "
                "The external clock starts at position seconds. Loop defaults to false so the "
                "recording plays once. Manual control, blackout, and the solar gate still win."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "show": {
                        "type": "object",
                        "description": "Compiled show or {analysis: {...}}.",
                    },
                    "analysis": {"type": "object"},
                    "clips": {"type": "array"},
                    "events": {"type": "array"},
                    "position": {"type": "number", "minimum": 0},
                    "loop": {"type": "boolean"},
                    "title": {"type": "string"},
                    "artist": {"type": "string"},
                },
                "additionalProperties": True,
            },
        },
        {
            "name": "set_music_mode",
            "description": (
                "Set the music operating mode: off, manual, choreographed, reactive, or ambient. "
                "manual and off hand control back to the palette and pause a musical clock."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["off", "manual", "choreographed", "reactive", "ambient"],
                    }
                },
                "required": ["mode"],
                "additionalProperties": False,
            },
        },
        {
            "name": "set_sync_offset",
            "description": (
                "Set the seconds added to the recording position before the lights render. "
                "Positive values make the show later. Range is -120 to 120. Use this for a "
                "known stream delay, not for beat-by-beat nudging."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"seconds": {"type": "number", "minimum": -120, "maximum": 120}},
                "required": ["seconds"],
                "additionalProperties": False,
            },
        },
        {
            "name": "inspect_midi",
            "description": "Inspect the controller MIDI match, beat times, estimated sections, instrument counts and saved cues without changing playback.",
            "inputSchema": {
                "type": "object",
                "properties": song,
                "required": ["artist", "title"],
                "additionalProperties": False,
            },
        },
        {
            "name": "save_choreography",
            "description": "Compile two-pole cues for automatic recall on the next matching artist and title. Start at beat zero, space changes by at least one second. Preview first. Does not interrupt playback.",
            "inputSchema": {
                "type": "object",
                "required": ["artist", "title", "cues"],
                "additionalProperties": False,
                "properties": {
                    **song,
                    "cues": {"type": "array", "minItems": 1, "maxItems": 128, "items": cue},
                    "preview": {"type": "boolean", "description": "True validates without saving."},
                    "replace": {
                        "type": "boolean",
                        "description": "Explicitly replace a previously authored show.",
                    },
                },
            },
        },
        {
            "name": "review_rotation",
            "description": "Read the last 100 radio plays with duration, heard BPM, MIDI match and saved show status.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    ]


def call_tool(client: ShowClient, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "review_rotation":
        return client._request("GET", path="/api/rotation")
    if name in ("inspect_midi", "save_choreography"):
        return client.author(name, args)
    if name == "get_show_state":
        return public_show(client.get_state())
    if name == "list_effects":
        return list_effects()
    if name == "set_effect":
        return set_effect(client, args)
    if name == "set_port":
        return set_port(client, args)
    if name == "set_stage":
        return set_stage(client, args)
    if name == "control_show":
        return control_show(client, args)
    if name == "place_clip":
        return place_clip(client, args)
    if name == "remove_clip":
        return remove_clip(client, args)
    if name == "get_music_state":
        return get_music_state(client)
    if name == "validate_arrangement":
        return validate_arrangement_tool(args)
    if name == "activate_music_show":
        return activate_music_show(client, args)
    if name == "set_music_mode":
        return set_music_mode(client, args)
    if name == "set_sync_offset":
        return set_sync_offset(client, args)
    raise ShowError(f"unknown tool: {name}")


def _result_message(result_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": result_id, "result": result}


def _error_message(result_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": result_id, "error": {"code": code, "message": message}}


def _tool_message(result_id: Any, payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    if not isinstance(payload, str):
        payload = json.dumps(payload)
    return _result_message(
        result_id,
        {"content": [{"type": "text", "text": payload}], "isError": is_error},
    )


def handle(client: ShowClient, message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    result_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if result_id is None and isinstance(method, str) and method.startswith("notifications/"):
        return None
    if method == "initialize":
        version = str(params.get("protocolVersion") or PROTOCOL)
        if not version.startswith("202"):
            version = PROTOCOL
        return _result_message(
            result_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "xmas-led", "version": "1.0.0"},
            },
        )
    if method == "ping":
        return _result_message(result_id, {})
    if method == "tools/list":
        return _result_message(result_id, {"tools": tool_definitions()})
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            payload = call_tool(client, name, arguments)
        except ShowError as exc:
            return _tool_message(result_id, str(exc), is_error=True)
        except (TypeError, ValueError) as exc:
            return _tool_message(result_id, str(exc), is_error=True)
        return _tool_message(result_id, payload)
    if result_id is None:
        return None
    return _error_message(result_id, -32601, f"method not found: {method}")


class Stdio:
    """MCP stdio. Grok sends one JSON object per line; the spec also allows headers."""

    def __init__(self) -> None:
        self.stdin = sys.stdin.buffer
        self.stdout = sys.stdout.buffer
        self._ndjson: bool | None = None

    def read_message(self) -> dict[str, Any] | None:
        while True:
            line = self.stdin.readline()
            if line == b"":
                return None
            if not line.strip():
                if self._ndjson is False:
                    break
                continue
            if self._ndjson is None and line.lstrip().startswith(b"{"):
                self._ndjson = True
            if self._ndjson:
                payload = json.loads(line.decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ShowError("expected a JSON object")
                return payload
            headers = self._header_block(line)
            length = int(headers.get("content-length", "0"))
            body = self.stdin.read(length)
            if len(body) < length:
                return None
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ShowError("expected a JSON object")
            return payload

    def _header_block(self, first: bytes) -> dict[str, str]:
        self._ndjson = False
        headers: dict[str, str] = {}
        current: bytes | None = first
        while current not in (b"\r\n", b"\n"):
            if current is None or current == b"":
                break
            decoded = current.decode("utf-8", errors="replace")
            if ":" in decoded:
                key, value = decoded.split(":", 1)
                headers[key.strip().lower()] = value.strip()
            current = self.stdin.readline()
        return headers

    def write_message(self, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if self._ndjson:
            self.stdout.write(raw + b"\n")
        else:
            self.stdout.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
        self.stdout.flush()


def serve(client: ShowClient) -> None:
    stdio = Stdio()
    while True:
        try:
            message = stdio.read_message()
        except json.JSONDecodeError:
            stdio.write_message(_error_message(None, -32700, "parse error"))
            continue
        if message is None:
            return
        try:
            response = handle(client, message)
        except Exception as exc:  # noqa: BLE001 — last-resort protocol guard
            print(f"mcp error: {exc}", file=sys.stderr)
            if message.get("id") is not None:
                stdio.write_message(_error_message(message.get("id"), -32603, "internal error"))
            continue
        if response is not None:
            stdio.write_message(response)


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP server for the xmas-led show")
    parser.add_argument(
        "--url",
        default=os.environ.get("XMAS_LED_URL", DEFAULT_URL),
        help="Base URL of the running web_ui (default: XMAS_LED_URL or http://127.0.0.1:8069)",
    )
    args = parser.parse_args()
    serve(ShowClient(args.url))


if __name__ == "__main__":
    main()
