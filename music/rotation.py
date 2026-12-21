"""Keep a local play history and fill missing charts between track changes."""

import sqlite3
import time
from pathlib import Path

from music.breaks import is_break_title
from music.choreography import author, show_id
from music.identify import match_show
from music.phrases import compose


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
        score = music.get("score_file") or (path.name if path else "")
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
                info = author("inspect_midi", args, library, catalog, generated=True)
                cues = compose(info)
                if not cues:
                    raise ValueError("Empty score")
                author("save_choreography", dict(args, cues=cues), library, catalog, generated=True)
                status = "generated"
        except ValueError:
            status = "needs review"
        with db:
            db.execute(
                "UPDATE plays SET status=? WHERE status='pending' AND artist=? AND title=?",
                (status, row["artist"], row["title"]),
            )
