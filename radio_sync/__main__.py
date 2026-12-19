"""List available inputs, or test a configured local receiver."""

import argparse
import json
from pathlib import Path

from .profile import Profile
from .receivers import discover
from .scheduler import Scheduler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["discover", "test", "calibrate"])
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    args = parser.parse_args()
    if args.action == "discover":
        print(json.dumps(discover(), indent=2))
        return
    p = Profile.read(json.loads(args.config.read_text())["radio"])
    if p.provider in ("stream", "manual"):
        parser.error("Configure a receiver first")
    result, message = Scheduler(p).perform(args.action)
    print(json.dumps(result or {"status": message}, indent=2))


if __name__ == "__main__":
    main()
