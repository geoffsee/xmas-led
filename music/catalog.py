"""JSON catalog of prepared shows.

One file per recording. Re-saving a recording replaces the previous document
so analysis is not repeated unless the caller asks for a new compile.
"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


class Catalog:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def path_for(self, recording_id: str) -> Path:
        safe = "".join(ch for ch in recording_id if ch.isalnum() or ch in "-_")
        if not safe:
            raise ValueError("recording id is empty")
        return self.root / f"{safe}.json"

    def save(self, recording_id: str, document: dict[str, Any], *, replace: bool = True) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.path_for(recording_id)
        data = json.dumps(document, indent=2, allow_nan=False) + "\n"
        stream = NamedTemporaryFile("w", dir=self.root, delete=False, encoding="utf-8")
        temp = Path(stream.name)
        try:
            with stream:
                stream.write(data)
            if replace:
                temp.replace(target)
            else:
                # Only one concurrent first save may claim this catalog entry.
                target.hardlink_to(temp)
        finally:
            temp.unlink(missing_ok=True)
        return target

    def load(self, recording_id: str) -> dict[str, Any] | None:
        target = self.path_for(recording_id)
        if not target.is_file():
            return None
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        return payload

    def list_ids(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(path.stem for path in self.root.glob("*.json"))
