"""Keep a local play history and fill missing charts between track changes."""

import sqlite3
import time
from bisect import bisect_left
from pathlib import Path

from music.breaks import is_break_title
from music.choreography import author, show_id
from music.identify import match_show


def compose(info):
    """Pick phrase boundaries and contrast from the actual MIDI density sections."""
    beats = info["beats"]
    theme = int(info["recording_id"][-4:], 16)
    colors = [["c92e34", "099368"], ["99dffc", "254bc2"], ["e5962f", "a01939"]][theme % 3]
    cues = []
    for section in info["sections"]:
        i = bisect_left(beats, section["start"])
        if i >= len(beats) or info["duration"] - beats[i] < 2:
            continue
        if cues and beats[i] - beats[cues[-1]["beat"]] < 3:
            continue
        role = section["role"] if cues else "intro"
        if role not in ("intro", "verse", "build", "chorus", "break", "outro"):
            role = "verse"
        if (
            role == "chorus"
            and cues
            and cues[-1]["role"] == "verse"
            and beats[i] - beats[cues[-1]["beat"]] >= 8
        ):
            cues[-1]["role"] = "build"
        options = {
            "intro": ("frostbloom", "candle", "twinkle"),
            "verse": ("braid", "jointbreathe", "climbring", "garlandsag"),
            "build": ("sharedclimb", "spinup"),
            "break": ("snowlock", "starfield", "aurora"),
            "chorus": ("peppermint", "counterrotate", "cometpair", "mirrorwind"),
            "outro": ("tiplantern", "embers"),
        }[role]
        effect = options[(theme + len(cues)) % len(options)]
        bright = role in ("build", "chorus")
        cues.append(
            {
                "beat": i,
                "label": section["label"],
                "left": effect,
                "right": effect,
                "colors": colors,
                "speed": 1.4 if bright else 0.72,
                "role": role,
                "motion": ("mirror", "relay", "bounce")[theme % 3] if bright else "off",
                "parts": "together" if bright else ("split", "answer", "swap")[len(cues) % 3],
            }
        )
    if len(cues) > 2:
        cues[-1].update(role="finale", sweep="rise", parts="together", label="Finale")
    return cues[:128]


class Rotation:
    def __init__(self, path):
        self.path = Path(path)
        self.current = None
        self.next_update = 0
        self.next_review = 0

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS plays
        (started integer, artist text,title text, track_id text, duration real,
        bpm real, score text, status text, PRIMARY KEY(started,track_id))""")
        return db

    def recent(self):
        if not self.path.exists():
            return []
        db = self.connect()
        try:
            return [
                dict(row)
                for row in db.execute("SELECT * FROM plays ORDER BY started DESC LIMIT 100")
            ]
        finally:
            db.close()

    def observe(self, track, music, library, catalog, learn):
        artist, title = track.get("artist", ""), track.get("title", "")
        if not artist or not title or is_break_title(title, artist) or music.get("on_break"):
            self.current = None
            return
        now = time.time()
        key = show_id(artist, title)
        new = self.current != key
        if not new and now < self.next_update:
            return
        self.next_update = now + 20
        if new:
            self.started = int(now - (track.get("elapsed") or 0))
            self.current = key
        f = music.get("features") or {}
        bpm = (
            f.get("bpm")
            if not new and f.get("bpm_confidence", 0) >= 0.55 and not f.get("speech")
            else None
        )
        path = library.match(artist, title)
        score = path.name if path else ""
        status = (
            "saved"
            if catalog.path_for(key).exists() or music.get("prepared_id")
            else ("pending" if score else "no MIDI")
        )
        db = self.connect()
        try:
            with db:
                db.execute(
                    """INSERT INTO plays VALUES (?,?,?,?,?,?,?,?)
                    ON CONFLICT(started,track_id) DO UPDATE SET bpm=coalesce(excluded.bpm,plays.bpm),
                    score=excluded.score,status=CASE WHEN plays.status='generated' AND excluded.status='saved'
                    THEN 'generated' ELSE excluded.status END""",
                    (
                        self.started,
                        artist,
                        title,
                        track.get("track_id") or key,
                        track.get("duration"),
                        bpm,
                        score,
                        status,
                    ),
                )
            if learn and (new or now >= self.next_review):
                self.next_review = now + 60
                self.review(db, library, catalog)
        finally:
            db.close()

    def review(self, db, library, catalog):
        row = db.execute(
            "SELECT * FROM plays WHERE status='pending' ORDER BY started DESC LIMIT 1"
        ).fetchone()
        if not row:
            return
        args = {"title": row["title"], "artist": row["artist"]}
        if row["duration"] and 45 <= row["duration"] <= 600:
            args["duration"] = row["duration"]
        status = "saved"
        try:
            if not catalog.path_for(
                show_id(row["artist"], row["title"])
            ).exists() and not match_show(catalog, row["artist"], row["title"]):
                info = author("inspect_midi", args, library, catalog)
                cues = compose(info)
                if not cues:
                    raise ValueError("Empty score")
                author("save_choreography", dict(args, cues=cues), library, catalog)
                status = "generated"
        except ValueError:
            status = "needs review"
        with db:
            db.execute(
                "UPDATE plays SET status=? WHERE status='pending' AND artist=? AND title=?",
                (status, row["artist"], row["title"]),
            )
