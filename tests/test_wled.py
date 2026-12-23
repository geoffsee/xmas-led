"""Exercise the dashboard's Art-Net routing without sending to live fixtures."""

import json
import socket
import unittest
from copy import deepcopy
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock, patch

import web_ui

KING = "192.0.2.10"
ESP = "192.0.2.11"


class WledTests(unittest.TestCase):
    def setUp(self):
        self.ports = {"1": {"universe": 0}, "2": {"universe": 1, "wled_ip": ESP}}
        self.frames = [[(10, 40, 20)] * 150, [(10, 40, 20)] * 149]
        self.previous = {}
        self.sock = Mock()

    def send(self, blackout=False):
        web_ui.send_outputs(
            self.sock, self.ports, self.frames, KING, "GRB", self.previous, blackout
        )

    def test_real_udp_packets(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver, socket.socket(
            socket.AF_INET, socket.SOCK_DGRAM
        ) as sender:
            receiver.bind(("127.0.0.1", 0))
            receiver.settimeout(1)
            self.ports["2"]["wled_ip"] = "127.0.0.1"
            with patch.object(web_ui, "ARTNET_PORT", receiver.getsockname()[1]):
                web_ui.send_outputs(sender, self.ports, self.frames, "127.0.0.1", "GRB", {})
            left = receiver.recv(600)
            right = receiver.recv(600)
        self.assertEqual(left[18:], bytes((40, 10, 20)) * 150)
        self.assertEqual(right[:18], b"Art-Net\0\0P\0\x0e\0\0\x01\0\x01\xc0")
        self.assertEqual(right[18:], bytes((10, 40, 20)) * 149 + b"\0")

    def test_switch_back_and_blackout(self):
        self.send()
        self.sock.sendto.assert_called_with(
            web_ui.build_artdmx(1, bytes((10, 40, 20)) * 149), (ESP, 6454)
        )
        self.frames = [[(0, 0, 0)] * len(frame) for frame in self.frames]
        self.send(blackout=True)
        self.sock.sendto.assert_any_call(web_ui.build_artdmx(1, bytes(447)), (ESP, 6454))
        self.sock.sendto.assert_any_call(web_ui.build_artdmx(1, bytes(510)), (KING, 6454))
        self.ports["2"]["wled_ip"] = ""
        self.sock.reset_mock()
        self.send()
        self.sock.sendto.assert_any_call(web_ui.build_artdmx(1, bytes(447)), (ESP, 6454))
        self.assertEqual(set(self.previous), {(KING, 0), (KING, 1)})

    def test_unreachable_first_receiver_does_not_block_second(self):
        self.sock.sendto.side_effect = [OSError("no route"), 448]
        with self.assertRaises(OSError):
            self.send()
        self.assertEqual(self.sock.sendto.call_args.args[1], (ESP, 6454))

    def test_dashboard_updates_only_routes(self):
        state = deepcopy(web_ui._state)
        state.update(streaming=False, target_ip=KING)
        with (
            patch.object(web_ui, "_state", state),
            ThreadingHTTPServer(("127.0.0.1", 0), web_ui.Handler) as server,
        ):
            thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                for value, status in [(ESP, 200), ("224.0.0.1", 400), ("invalid", 400), ("", 200)]:
                    client = HTTPConnection(*server.server_address, timeout=2)
                    data = json.dumps({"ports": {"2": {"wled_ip": value}}})
                    client.request("POST", "/api/state", data, {"Content-Type": "application/json"})
                    response = client.getresponse()
                    response.read()
                    client.close()
                    self.assertEqual(response.status, status)
                    self.assertEqual(state["ports"]["2"]["wled_ip"], ESP if value else "")
                    self.assertFalse(state["streaming"])
                    self.assertEqual(state["target_ip"], KING)
            finally:
                server.shutdown()
                thread.join()
