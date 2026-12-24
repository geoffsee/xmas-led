import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from radio_sync.watchdog import recover as w


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"FM_PORT": "1-1.1", "FM_SERIAL": "abc"}
        self.disk = {"DISK_PORT": "1-1.2", "DISK_MOUNT": "/mnt/test", "DISK_UUID": "123"}
        for name, value in (("USB", self.root), ("STATE", self.root / "state")):
            mock = patch.object(w, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        for hub, prefix in (("1-1:1.0", "1-1"), ("2-0:1.0", "usb2")):
            for i in range(1, 5):
                port = self.root / hub / f"{prefix}-port{i}"
                port.mkdir(parents=True)
                (port / "disable").write_text("0")
                (port / "state").write_text("default")
        (self.root / "1-1").mkdir()
        (self.root / "1-1/idVendor").write_text("2109")
        (self.root / "1-1/idProduct").write_text("3431")

    def test_threshold_cooldown_and_cap(self):
        state = {}
        for status, now, expected in [
            ("failed", 0, False),
            ("failed", 300, False),
            ("present", 301, False),
            ("failed", 302, False),
            ("absent", 410, False),
            ("failed", 420, False),
            ("failed", 539, False),
            ("failed", 540, True),
            ("failed", 600, False),
            ("failed", 800, False),
            ("failed", 2340, True),
            ("failed", 2400, False),
            ("failed", 5000, False),
            ("failed", 90000, True),
        ]:
            self.assertEqual(w.due(state, status, now), expected)

    def test_topology(self):
        original = w.read

        def read(path):
            return "Raspberry Pi 4 Model B" if path.name == "model" else original(path)

        with patch.object(w, "read", read):
            self.assertEqual(w.inspect(self.env), "failed")
            (w.controls()[0].parent / "state").write_text("not attached")
            self.assertEqual(w.inspect(self.env), "absent")
            receiver = self.root / "1-1.1"
            receiver.mkdir()
            for key, val in zip(
                ("idVendor", "idProduct", "serial"), ("0bda", "2838", "abc"), strict=True
            ):
                (receiver / key).write_text(val)
            self.assertEqual(w.inspect(self.env), "present")
            with self.assertRaises(RuntimeError):
                w.inspect(dict(self.env, FM_SERIAL="other"))
            (self.root / "2-1").mkdir()
            with self.assertRaises(RuntimeError):
                w.inspect(self.env)

    def test_disk_layout(self):
        (self.root / "a/host1/target1/b/block/sda").mkdir(parents=True)
        part = {"type": "part", "uuid": "123", "mountpoints": ["/mnt/test"]}
        disk = {"type": "disk", "mountpoints": [], "children": [part]}
        for count in (1, 2):
            disk["children"] = [part] * count
            with patch.object(
                w, "run", side_effect=["UUID=123", json.dumps({"blockdevices": [disk]})]
            ):
                if count == 1:
                    w.check_storage(self.root, "/mnt/test", "123")
                else:
                    with self.assertRaises(ValueError):
                        w.check_storage(self.root, "/mnt/test", "123")

    def test_busy_drive(self):
        with (
            patch.object(w, "run", side_effect=[subprocess.CalledProcessError(1, "umount"), "123"]),
            patch.object(w.os.path, "ismount", return_value=True),
            patch.object(w.time, "sleep") as sleep,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            w.cycle({}, self.disk)
        self.assertFalse(any(c.args == (35,) for c in sleep.call_args_list))
        self.assertTrue(all(w.read(p) == "0" for p in w.controls()))

    def test_restore_after_interruption(self):
        def interrupt(seconds):
            if seconds == 35:
                self.assertTrue(all(w.read(p) == "1" for p in w.controls()))
                raise InterruptedError

        with (
            patch.object(w.time, "sleep", interrupt),
            patch.object(w, "run", side_effect=["", "", "123"]) as run,
            patch.object(w.os.path, "ismount", return_value=False),
            self.assertRaises(InterruptedError),
        ):
            w.cycle({}, self.disk)
        self.assertTrue(all(w.read(p) == "0" for p in w.controls()))
        self.assertEqual(run.call_args_list[1].args, ("mount", "/mnt/test"))
        self.assertNotIn("pending", json.loads(w.read(w.STATE)))
