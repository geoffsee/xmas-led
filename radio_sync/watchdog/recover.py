"""Opt-in Raspberry Pi 4 USB recovery. Run only from the root-owned timer."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

USB = Path("/sys/bus/usb/devices")
STATE = Path("/run/xmas-fm-watchdog.json")


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def read(path):
    return path.read_text().strip()


def save(state):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state))
    temp.replace(STATE)


def controls():
    paths = [
        USB / hub / f"{prefix}-port{i}/disable"
        for hub, prefix in (("1-1:1.0", "1-1"), ("2-0:1.0", "usb2"))
        for i in range(1, 5)
    ]
    if not all(p.is_file() for p in paths):
        raise RuntimeError("Missing Pi 4 USB port controls")
    return paths


def check_storage(device, mount, uuid):
    if not mount.startswith("/mnt/") or ".." in mount.split("/"):
        raise RuntimeError("Expected a dedicated mount under /mnt")
    if run("findmnt", "--fstab", "-rn", "-o", "SOURCE", "-M", mount) != "UUID=" + uuid:
        raise RuntimeError("Expected a matching fstab entry")
    disks = list(device.glob("*/host*/target*/*/block/*"))
    if len(disks) != 1:
        raise RuntimeError("Expected one USB disk")
    (disk,) = json.loads(
        run("lsblk", "-J", "-o", "NAME,TYPE,UUID,MOUNTPOINTS", "/dev/" + disks[0].name)
    )["blockdevices"]
    (part,) = disk["children"]
    if (
        disk["type"] != "disk"
        or disk["mountpoints"]
        or part["type"] != "part"
        or part.get("children")
        or part["uuid"] != uuid
        or part["mountpoints"] != [mount]
    ):
        raise RuntimeError("Unexpected USB disk layout or mount")


def inspect(env):
    if not read(Path("/proc/device-tree/model")).startswith("Raspberry Pi 4 Model B"):
        raise RuntimeError("Only Raspberry Pi 4 Model B is supported")
    if (read(USB / "1-1/idVendor"), read(USB / "1-1/idProduct")) != ("2109", "3431"):
        raise RuntimeError("Unexpected USB hub")
    if any(read(p) != "0" for p in controls()):
        raise RuntimeError("USB port already disabled")
    port = env["FM_PORT"]
    if not re.fullmatch(r"1-1\.[1-4]", port) or not env["FM_SERIAL"]:
        raise RuntimeError("Configure receiver port and serial")
    devices = {p.name for p in USB.iterdir() if "-" in p.name and ":" not in p.name}
    extra = devices - {"1-1", port}
    if extra:
        storage = env.get("DISK_PORT", "")
        if extra != {storage} or not re.fullmatch(r"1-1\.[1-4]", storage):
            raise RuntimeError(f"Unexpected USB devices: {extra}")
        check_storage(USB / storage, env["DISK_MOUNT"], env["DISK_UUID"])
    elif env.get("DISK_PORT"):
        raise RuntimeError("Expected USB disk missing")
    if port in devices:
        identity = tuple(read(USB / port / k) for k in ("idVendor", "idProduct", "serial"))
        if identity != ("0bda", "2838", env["FM_SERIAL"]):
            raise RuntimeError("Receiver identity changed")
        return "present"
    status = read(USB / f"1-1:1.0/1-1-port{port[-1]}/state")
    return "failed" if status == "default" else "absent"


def due(state, status, now):
    if status == "present":
        state["armed"] = True
    if status != "failed" or not state.get("armed"):
        state.pop("since", None)
        return False
    since = state.setdefault("since", now)
    attempts = [t for t in state.get("attempts", []) if now - t < 86400]
    if now - since < 120 or len(attempts) >= 2 or (attempts and now - attempts[-1] < 1800):
        return False
    state["attempts"] = [*attempts, now]
    state.pop("since")
    return True


def restore(state):
    errors = []
    for path in controls():
        try:
            if read(path) != "0":
                path.write_text("0")
        except OSError as exc:
            errors.append(str(exc))
    if errors:
        raise RuntimeError(str(errors))
    mount = state["pending"]
    if mount:
        for _ in range(60):
            if Path("/dev/disk/by-uuid", state["uuid"]).exists():
                break
            time.sleep(1)
        if not os.path.ismount(mount):
            run("mount", mount)
        if run("findmnt", "-rn", "-o", "UUID", "-M", mount) != state["uuid"]:
            raise RuntimeError("USB disk did not return")
    del state["pending"]
    save(state)


def cycle(state, env):
    mount = env["DISK_MOUNT"] if env.get("DISK_PORT") else ""
    state.update(pending=mount, uuid=env.get("DISK_UUID"))
    save(state)
    try:
        if mount:
            run("umount", mount)  # Never force or lazy-unmount a busy disk.
        for path in controls():
            path.write_text("1")
        time.sleep(35)
    finally:
        restore(state)


def main():
    state = json.loads(read(STATE)) if STATE.exists() else {}
    if "pending" in state:
        restore(state)
        return
    try:
        status = inspect(os.environ)
    except Exception:
        state.pop("since", None)
        save(state)
        raise
    recover = due(state, status, time.monotonic())
    save(state)
    if recover:
        print("Persistent USB enumeration failure, cycling Pi USB power", flush=True)
        cycle(state, os.environ)
        time.sleep(10)
        if inspect(os.environ) != "present":
            raise RuntimeError("Receiver did not return after USB cycle")
        print("FM receiver detected after USB cycle")


if __name__ == "__main__":
    main()
