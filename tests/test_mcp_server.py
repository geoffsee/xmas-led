"""MCP server talks to the show's HTTP API, not to the browser."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import mcp_server  # noqa: E402


class FakeShow:
    def __init__(self) -> None:
        self.state = {
            "target_ip": "192.168.1.50",
            "mode": "candycane",
            "speed": 0.8,
            "streaming": True,
            "color_order": "GRB",
            "schedule_enabled": True,
            "force_on": False,
            "schedule_active": True,
            "schedule_on": "manual",
            "schedule_off": "manual",
            "last_send_ok": True,
            "last_error": "",
            "ports": {
                "1": {"universe": 0, "pixels": 150, "r": 180, "g": 40, "b": 28, "enabled": True},
                "2": {"universe": 1, "pixels": 150, "r": 20, "g": 90, "b": 55, "enabled": True},
            },
            "arrangement": {
                "playing": False,
                "loop": True,
                "playhead": 0,
                "length": 0,
                "clip_id": None,
                "clip_mode": None,
                "clips": [],
            },
        }
        self.posts: list[dict] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                return

            def _send(self, code: int, payload: dict) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                self._send(200, owner.state)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode() or "{}")
                owner.posts.append(body)
                if "mode" in body:
                    owner.state["mode"] = body["mode"]
                if "speed" in body:
                    owner.state["speed"] = body["speed"]
                if "schedule_enabled" in body:
                    owner.state["schedule_enabled"] = body["schedule_enabled"]
                if "force_on" in body:
                    owner.state["force_on"] = body["force_on"]
                if "streaming" in body:
                    owner.state["streaming"] = body["streaming"]
                ports = body.get("ports") or {}
                for key, patch in ports.items():
                    owner.state["ports"][key].update(patch)
                arr = body.get("arrangement")
                if isinstance(arr, dict):
                    if "clips" in arr:
                        owner.state["arrangement"]["clips"] = arr["clips"]
                    if "loop" in arr:
                        owner.state["arrangement"]["loop"] = arr["loop"]
                    action = arr.get("action")
                    if action == "play":
                        owner.state["arrangement"]["playing"] = True
                    elif action in ("pause", "stop"):
                        owner.state["arrangement"]["playing"] = False
                self._send(200, owner.state)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


class ShowToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.show = FakeShow()
        self.client = mcp_server.ShowClient(self.show.url)

    def tearDown(self) -> None:
        self.show.close()

    def test_set_effect_sends_only_the_change(self) -> None:
        result = mcp_server.set_effect(self.client, {"mode": "aurora", "speed": 1.2})
        self.assertEqual(result["show"]["mode"], "aurora")
        self.assertEqual(result["show"]["speed"], 1.2)
        self.assertEqual(self.show.posts[-1], {"mode": "aurora", "speed": 1.2})

    def test_speed_change_does_not_send_mode(self) -> None:
        mcp_server.set_effect(self.client, {"speed": 0.5})
        self.assertEqual(self.show.posts[-1], {"speed": 0.5})
        self.assertNotIn("mode", self.show.posts[-1])

    def test_set_port_does_not_pause_via_mode(self) -> None:
        mcp_server.set_port(self.client, {"port": "2", "color": "#00ff00"})
        body = self.show.posts[-1]
        self.assertNotIn("mode", body)
        self.assertEqual(body["ports"]["2"], {"r": 0, "g": 255, "b": 0})

    def test_blackout_sets_solid_black_and_clears_orphans(self) -> None:
        mcp_server.set_stage(self.client, {"action": "blackout"})
        body = self.show.posts[-1]
        self.assertEqual(body["mode"], "solid")
        self.assertTrue(body["hard_blackout"])
        self.assertEqual(body["ports"]["1"], {"r": 0, "g": 0, "b": 0})
        self.assertEqual(body["ports"]["2"], {"r": 0, "g": 0, "b": 0})

    def test_place_clip_appends_on_the_requested_lane(self) -> None:
        placed = mcp_server.place_clip(
            self.client, {"mode": "twins", "port": "2", "duration": 12}
        )
        clip = placed["clip"]
        self.assertEqual(clip["port"], "2")
        self.assertEqual(clip["mode"], "twins")
        self.assertEqual(clip["duration"], 12)
        saved = self.show.posts[-1]["arrangement"]["clips"]
        self.assertEqual(saved, [clip])

    def test_overlapping_clip_is_rejected_before_a_write(self) -> None:
        mcp_server.place_clip(self.client, {"mode": "twins", "port": "1", "start": 0, "duration": 10})
        posts = len(self.show.posts)
        with self.assertRaises(mcp_server.ShowError):
            mcp_server.place_clip(
                self.client, {"mode": "aurora", "port": "1", "start": 5, "duration": 10}
            )
        self.assertEqual(len(self.show.posts), posts)

    def test_play_requires_a_clip(self) -> None:
        with self.assertRaises(mcp_server.ShowError):
            mcp_server.control_show(self.client, {"action": "play"})
        self.assertEqual(self.show.posts, [])

    def test_play_sends_the_transport_action(self) -> None:
        mcp_server.place_clip(self.client, {"mode": "candycane", "port": "1", "duration": 8})
        result = mcp_server.control_show(self.client, {"action": "play", "loop": True})
        self.assertTrue(result["show"]["arrangement"]["playing"])
        self.assertEqual(self.show.posts[-1]["arrangement"]["action"], "play")

    def test_music_show_is_validated_before_post(self) -> None:
        with self.assertRaises(mcp_server.ShowError):
            mcp_server.activate_music_show(self.client, {"show": {"clips": []}})
        self.assertEqual(self.show.posts, [])
        analysis = {
            "recording": {"title": "Carol", "duration": 8},
            "tempo": {"bpm": 120, "confidence": 1},
            "key": {"mode": "major", "tonic": "C", "confidence": 0.4},
            "beats": [i * 0.5 for i in range(16)],
            "downbeats": [0, 2, 4, 6],
            "sections": [
                {"start": 0, "end": 4, "label": "Verse"},
                {"start": 4, "end": 8, "label": "Chorus"},
            ],
        }
        result = mcp_server.activate_music_show(
            self.client, {"show": {"analysis": analysis}, "position": 4}
        )
        self.assertTrue(result["ok"])
        posted = self.show.posts[-1]["music"]
        self.assertEqual(posted["action"], "activate")
        self.assertEqual(posted["position"], 4)
        errors = mcp_server.validate_arrangement_tool(
            {
                "clips": [
                    {"id": "a", "mode": "candle", "port": "1", "start": 0, "duration": 4},
                    {"id": "b", "mode": "aurora", "port": "1", "start": 1, "duration": 4},
                ]
            }
        )
        self.assertFalse(errors["ok"])


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=2)
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe is not None and not pipe.closed:
            pipe.close()


def _frame(payload: dict) -> bytes:
    raw = json.dumps(payload).encode()
    return f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw


def _read_frame(stream) -> dict:
    headers = b""
    while b"\r\n\r\n" not in headers:
        chunk = stream.read(1)
        if not chunk:
            raise AssertionError("server closed stdout")
        headers += chunk
    length = int(headers.decode().split("Content-Length:", 1)[1].split("\r\n", 1)[0].strip())
    return json.loads(stream.read(length).decode())


class StdioProtocolTests(unittest.TestCase):
    def test_initialize_list_and_call(self) -> None:
        show = FakeShow()
        self.addCleanup(show.close)
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "mcp_server.py"), "--url", show.url],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(_stop, proc)
        assert proc.stdin and proc.stdout
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
                }
            )
        )
        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        proc.stdin.write(_frame({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}))
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "get_show_state", "arguments": {}},
                }
            )
        )
        proc.stdin.flush()
        init = _read_frame(proc.stdout)
        listed = _read_frame(proc.stdout)
        called = _read_frame(proc.stdout)
        self.assertEqual(init["result"]["serverInfo"]["name"], "xmas-led")
        names = [tool["name"] for tool in listed["result"]["tools"]]
        self.assertEqual(names, list(mcp_server.TOOL_NAMES))
        body = json.loads(called["result"]["content"][0]["text"])
        self.assertEqual(body["mode"], "candycane")
        self.assertFalse(called["result"]["isError"])
        proc.stdin.close()
        proc.wait(timeout=3)

    def test_ndjson_handshake_matches_grok(self) -> None:
        show = FakeShow()
        self.addCleanup(show.close)
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "mcp_server.py"), "--url", show.url],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(_stop, proc)
        assert proc.stdin and proc.stdout
        message = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {}},
        }
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        proc.stdin.flush()
        reply = json.loads(proc.stdout.readline().decode())
        self.assertEqual(reply["id"], 0)
        self.assertEqual(reply["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(reply["result"]["serverInfo"]["name"], "xmas-led")
        proc.stdin.close()
        proc.wait(timeout=3)


class ReachabilityTests(unittest.TestCase):
    def test_client_reports_a_down_server(self) -> None:
        client = mcp_server.ShowClient("http://127.0.0.1:9")
        with self.assertRaises(mcp_server.ShowError) as caught:
            client.get_state()
        self.assertIn("cannot reach the show", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
