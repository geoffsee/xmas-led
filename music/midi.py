"""Match a station title to a MIDI file and turn that score into a show.

Filenames are the catalog. Sparse stretches become intros and breaks, dense
stretches become choruses, and the note grid itself is kept: the top of each
chord rides the helix, the bottom sits at the base, and kicks and snares hit
when the score says so. Times are stretched onto the station's duration.
"""

from __future__ import annotations

import re
import struct
from itertools import pairwise
from pathlib import Path
from typing import Any

_STOP = frozenset(
    "a an the of and to for feat ft featuring remix remastered remaster mono stereo "
    "version edit radio single album kar karaoke mm gm xg".split()
)
# Small words a station or a filename may drop. ``It's Beginning to Look Like
# Christmas`` still has to find ``It's Beginning to Look a Lot Like Christmas``.
_OPTIONAL = _STOP | {"its", "lot"}


def compact_title(title: str) -> str:
    """Letters and digits only, after dropping parentheticals and a trailing tag.

    Small words stay in the string. ``Joy to the World`` has to find
    ``joytotheworld`` inside a filename, and stripping them would miss.
    """
    text = title.lower()
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"\b(feat|ft|featuring)\b.*$", " ", text)
    text = re.sub(
        r"\b(remaster(?:ed)?|mono|stereo|radio edit|single version|album version)\b",
        " ",
        text,
    )
    return re.sub(r"[^a-z0-9]", "", text)


def content_words(name: str) -> list[str]:
    """Words that identify a title. Fillers and file hashes are left out."""
    text = name.lower().replace("'", "").replace("’", "").replace("`", "")
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"\b(feat|ft|featuring)\b.*$", " ", text)
    words = []
    for word in re.findall(r"[a-z0-9]+", text):
        if word in _OPTIONAL or word.isdigit():
            continue
        if len(word) >= 8 and all(char in "0123456789abcdef" for char in word):
            continue
        if len(word) < 2:
            continue
        words.append(word)
    return words


def _ordered(need: list[str], have: list[str]) -> bool:
    """True when every word in ``need`` appears in ``have``, in order."""
    index = 0
    for word in have:
        if index < len(need) and word == need[index]:
            index += 1
    return bool(need) and index == len(need)


def title_forms(title: str) -> list[str]:
    """Spellings of a title that can sit inside a filename.

    A leading ``it's`` or ``the`` is optional, because many files drop it.
    The bare word ``christmas`` is not a title.
    """
    base = compact_title(title)
    forms: list[str] = []
    pending = [base]
    for prefix in ("its", "the"):
        extra = [item[len(prefix) :] for item in pending if item.startswith(prefix)]
        pending.extend(extra)
    seen: set[str] = set()
    for item in pending:
        if len(item) < 8 or item in {"christmas", "xmas"} or item in seen:
            continue
        seen.add(item)
        forms.append(item)
    return forms


class MidiLibrary:
    """One directory of ``.mid`` files. Scanning is explicit so tests stay small."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._durations = {}
        self._files: list[tuple[str, list[str], Path]] = []

    def scan(self) -> int:
        self._durations.clear()
        self._files = []
        if not self.root.is_dir():
            return 0
        for path in sorted(self.root.rglob("*")):
            if (
                path.name.startswith(".")
                or path.suffix.lower() not in {".mid", ".midi"}
                or not path.is_file()
            ):
                continue
            self._files.append((compact_title(path.stem), content_words(path.stem), path))
        return len(self._files)

    def native_duration(self, path):
        if path not in self._durations:
            try:
                self._durations[path] = (read_score(path, duration_only=True) or {}).get(
                    "duration", 0
                )
            except (OSError, struct.error):
                self._durations[path] = 0
        return self._durations[path]

    def saved_duration(self, name):
        self._rescan_if_changed()
        return next(
            (self.native_duration(path) for _, _, path in self._files if path.name == name), 0
        )

    def match(self, artist: str, title: str, duration: float = 0) -> Path | None:
        """The file whose name is the station title, preferring the artist's name."""
        self._rescan_if_changed()
        forms = title_forms(title)
        if not forms:
            return None
        artist_words = [
            word
            for word in re.findall(r"[a-z0-9]+", artist.lower())
            if word not in _STOP and len(word) >= 5
        ]
        parts = content_words(title)
        part_len = sum(len(word) for word in parts)
        best: tuple[tuple[int, int, float, float], Path] | None = None
        for stem, words, path in self._files:
            matched = max((len(form) for form in forms if form in stem), default=0)
            if part_len >= 8 and _ordered(parts, words):
                extras = [word for word in words if word not in parts and word not in artist_words]
                if not extras:
                    matched = max(matched, part_len)
            if not matched:
                continue
            artist_hit = 1 if any(word in stem for word in artist_words) else 0
            ratio = matched / max(1, len(stem))
            # A longer title hit beats a short shared word. Artist, then tightness.
            fit = 0.0
            if duration:
                native = self.native_duration(path)
                if not native:
                    continue
                fit = min(native, duration) / max(native, duration)
            rank = (artist_hit, matched, fit, ratio)
            if best is None or rank > best[0]:
                best = (rank, path)
        return None if best is None else best[1]

    def _rescan_if_changed(self) -> None:
        """Pick up files dropped in the folder without restarting the controller."""
        if not self.root.is_dir():
            return
        stamp = self.root.stat().st_mtime_ns
        if stamp == getattr(self, "_stamp", None):
            return
        self.scan()
        self._stamp = self.root.stat().st_mtime_ns


def _varlen(data: bytes, index: int) -> tuple[int, int]:
    value = 0
    while index < len(data):
        byte = data[index]
        index += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, index
    return value, index


def _seconds(tick: int, tempos: list[tuple[int, int]], division: int) -> float:
    last_tick = 0
    last_us = 500_000
    acc = 0.0
    for change, us in tempos:
        if change >= tick:
            break
        acc += (change - last_tick) * last_us / division / 1_000_000
        last_tick = change
        last_us = us
    acc += (tick - last_tick) * last_us / division / 1_000_000
    return acc


def read_score(path: str | Path, *, duration_only=False) -> dict[str, Any] | None:
    """Note-on times, a tempo, and the score duration. None when the file is unusable."""
    raw = Path(path).read_bytes()
    if len(raw) < 14 or raw[:4] != b"MThd":
        return None
    header_len = struct.unpack(">I", raw[4:8])[0]
    _fmt, tracks, division = struct.unpack(">HHH", raw[8:14])
    if division & 0x8000 or division <= 0:
        return None
    onsets: list[tuple[int, int, int, int]] = []
    releases = {}
    signatures = {}
    tempos = [(0, 500_000)]
    index = 8 + header_len
    end_tick = 0
    for _ in range(tracks):
        if raw[index : index + 4] != b"MTrk":
            break
        length = struct.unpack(">I", raw[index + 4 : index + 8])[0]
        body = raw[index + 8 : index + 8 + length]
        index += 8 + length
        cursor = 0
        tick = 0
        active = {}
        running: int | None = None
        while cursor < len(body):
            delta, cursor = _varlen(body, cursor)
            tick += delta
            if cursor >= len(body):
                break
            status = body[cursor]
            if status < 0x80:
                if running is None:
                    break
                status = running
            else:
                cursor += 1
                if status < 0xF0:
                    running = status
            kind = status & 0xF0
            if status == 0xFF:
                if cursor >= len(body):
                    break
                meta = body[cursor]
                cursor += 1
                size, cursor = _varlen(body, cursor)
                payload = body[cursor : cursor + size]
                cursor += size
                if meta == 0x59 and len(payload) == 2:
                    signatures[tick] = tuple(payload)
                if meta == 0x51 and len(payload) == 3:
                    us = (payload[0] << 16) | (payload[1] << 8) | payload[2]
                    if us > 0:
                        tempos.append((tick, us))
                running = None
            elif status in (0xF0, 0xF7):
                size, cursor = _varlen(body, cursor)
                cursor += size
                running = None
            elif kind in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                if cursor + 1 >= len(body):
                    break
                note = body[cursor]
                velocity = body[cursor + 1]
                cursor += 2
                voice = (status & 0x0F, note)
                if kind in (0x80, 0x90) and voice in active:
                    start = active.pop(voice)
                    releases[start, note] = max(tick, releases.get((start, note), 0))
                if kind == 0x90 and velocity > 0:
                    if voice[0] != _DRUM_CHANNEL:
                        active[voice] = tick
                    onsets.append((tick, note, velocity, status & 0x0F))
                    end_tick = max(end_tick, tick)
                else:
                    end_tick = max(end_tick, tick)
            elif kind in (0xC0, 0xD0):
                cursor += 1
                end_tick = max(end_tick, tick)
            else:
                break
    if not onsets or end_tick <= 0:
        return None
    tempos.sort(key=lambda change: change[0])
    duration = _seconds(end_tick, tempos, division)
    if duration < 8 or len(onsets) < 8:
        return None
    if duration_only:
        return {"duration": duration}
    notes = [
        (_seconds(tick, tempos, division), pitch, velocity, channel)
        for tick, pitch, velocity, channel in onsets
    ]
    times = [item[0] for item in notes]
    first_us = 500_000
    for tick, us in tempos:
        if tick == 0:
            first_us = us
    bpm = 60_000_000 / first_us
    return {
        "onsets": times,
        "holds": [
            (_seconds(start, tempos, division), pitch, _seconds(end, tempos, division))
            for (start, pitch), end in releases.items()
            if end - start >= division
        ],
        "key_changes": [
            _seconds(tick, tempos, division)
            for (_, old), (tick, new) in pairwise(sorted(signatures.items()))
            if old != new
        ],
        "notes": notes,
        "duration": duration,
        "bpm": bpm,
        "beats": [
            _seconds(t, tempos, division)
            for t in range(0, min(end_tick, division * 2000), division)
        ],
    }


def _sections(onsets: list[float], duration: float) -> list[dict[str, Any]]:
    hop = 2.0
    window = 2.0
    bins: list[tuple[float, float, int]] = []
    start = 0.0
    while start < duration - 0.5:
        end = min(duration, start + window)
        count = sum(1 for onset in onsets if start <= onset < end)
        bins.append((start, end, count))
        start += hop
    if not bins:
        return [{"start": 0.0, "end": duration, "role": "phrase", "label": "Phrase"}]
    counts = sorted(item[2] for item in bins)
    low = counts[max(0, int(len(counts) * 0.35) - 1)]
    high = counts[min(len(counts) - 1, int(len(counts) * 0.7))]
    if high <= low:
        high = low + 1
    labeled: list[tuple[float, float, str]] = []
    for begin, end, count in bins:
        if count >= high:
            role = "chorus"
        elif count <= low:
            role = "break"
        else:
            role = "verse"
        labeled.append((begin, end, role))
    merged: list[list[Any]] = [[labeled[0][0], labeled[0][1], labeled[0][2]]]
    for begin, end, role in labeled[1:]:
        if role == merged[-1][2]:
            merged[-1][1] = end
        else:
            merged.append([begin, end, role])
    folded: list[list[Any]] = [merged[0]]
    for piece in merged[1:]:
        if piece[1] - piece[0] < 4.0:
            folded[-1][1] = piece[1]
        else:
            folded.append(piece)
    if folded[0][2] == "break":
        folded[0][2] = "intro"
    if len(folded) > 1 and folded[-1][2] == "break":
        folded[-1][2] = "outro"
    labels = {
        "intro": "Intro",
        "verse": "Verse",
        "chorus": "Chorus",
        "break": "Break",
        "build": "Build",
        "outro": "Outro",
        "phrase": "Phrase",
    }
    return [
        {
            "start": round(float(piece[0]), 4),
            "end": round(float(piece[1]), 4),
            "role": piece[2],
            "label": labels[piece[2]],
        }
        for piece in folded
    ]


# General MIDI percussion. Channel 10 is stored as 9.
_KICK = frozenset({35, 36})
_SNARE = frozenset({38, 40})
_DRUM_CHANNEL = 9


def _clusters(
    pitched: list[tuple[float, int, int]], window: float
) -> list[list[tuple[float, int, int]]]:
    groups: list[list[tuple[float, int, int]]] = []
    current: list[tuple[float, int, int]] = []
    begin = -1.0
    for item in pitched:
        if not current or item[0] - begin <= window:
            if not current:
                begin = item[0]
            current.append(item)
        else:
            groups.append(current)
            current = [item]
            begin = item[0]
    if current:
        groups.append(current)
    return groups


def _thin(rows: list[dict[str, Any]], gap: float) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    last = -10.0
    for row in rows:
        if row["t"] - last < gap:
            continue
        kept.append(row)
        last = row["t"]
    return kept


def _cover(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Keep events spread across the whole song, not just its opening."""
    rows = sorted(rows, key=lambda item: float(item["t"]))
    if len(rows) <= limit or len(rows) < 2:
        return rows
    span = float(rows[-1]["t"]) - float(rows[0]["t"])
    return _thin(rows, max(0.04, span / max(1, limit)))


def perform(
    raw_notes: list[tuple[float, int, int, int]], scale: float, target: float
) -> list[dict[str, Any]]:
    """Melody, bass, kick, and snare on the station clock.

    A chord keeps its top note and, when it sits well below, its bottom note.
    Hats, rides, and inner voices are left out so the helix reads the line
    instead of every key that went down.
    """
    scale = scale if scale > 0 else 1.0
    pitched: list[tuple[float, int, int]] = []
    drums: list[tuple[float, str, int]] = []
    for native, pitch, velocity, channel in raw_notes:
        when = float(native) * scale
        if when < 0 or when >= target or velocity <= 0:
            continue
        if channel == _DRUM_CHANNEL:
            if pitch in _KICK:
                drums.append((when, "kick", velocity))
            elif pitch in _SNARE:
                drums.append((when, "snare", velocity))
            continue
        pitched.append((when, int(pitch), int(velocity)))
    pitched.sort()
    drums.sort()
    melody: list[tuple[float, int, int]] = []
    bass: list[tuple[float, int, int]] = []
    window = 0.09 if len(pitched) > 900 else 0.045
    for group in _clusters(pitched, window):
        if len(group) == 1:
            note = group[0]
            if note[1] <= 50:
                bass.append(note)
            else:
                melody.append(note)
            continue
        top = max(group, key=lambda item: (item[1], item[2]))
        bottom = min(group, key=lambda item: (item[1], -item[2]))
        melody.append(top)
        if bottom[1] <= top[1] - 7 and bottom[1] <= 58:
            bass.append(bottom)
    pitches = [item[1] for item in melody] + [item[1] for item in bass]
    if pitches:
        low = float(min(pitches))
        high = float(max(pitches))
    else:
        low, high = 48.0, 84.0
    if high - low < 12:
        mid = (high + low) / 2.0
        low, high = mid - 6.0, mid + 6.0
    span = high - low

    def row(when: float, pitch: int, velocity: int, kind: str, decay: float) -> dict[str, Any]:
        return {
            "t": round(when, 4),
            "d": decay,
            "kind": kind,
            "pitch": pitch,
            "pos": round(min(1.0, max(0.0, (pitch - low) / span)), 4),
            "v": round(min(1.0, max(0.0, velocity / 127.0)), 4),
        }

    performed: list[dict[str, Any]] = []
    melody.sort()
    for index, (when, pitch, velocity) in enumerate(melody):
        nxt = melody[index + 1][0] if index + 1 < len(melody) else when + 0.28
        decay = min(0.32, max(0.07, nxt - when))
        performed.append(row(when, pitch, velocity, "melody", round(decay, 4)))
    for when, pitch, velocity in bass:
        performed.append(row(when, pitch, velocity, "bass", 0.2))
    for when, kind, velocity in drums:
        decay = 0.1 if kind == "snare" else 0.14
        # Drums have no pitch. Kicks bloom from the base; snares sit up the cane.
        performed.append(
            {
                "t": round(when, 4),
                "d": decay,
                "kind": kind,
                "pos": 0.15 if kind == "kick" else 0.72,
                "v": round(min(1.0, max(0.0, velocity / 127.0)), 4),
            }
        )
    melody_rows = _cover([item for item in performed if item["kind"] == "melody"], 640)
    for index, row in enumerate(melody_rows):
        nxt = melody_rows[index + 1]["t"] if index + 1 < len(melody_rows) else row["t"] + 0.55
        row["d"] = round(min(0.55, max(0.07, nxt - row["t"])), 4)
    bass_rows = _cover([item for item in performed if item["kind"] == "bass"], 280)
    drum_rows = _cover(
        _thin([item for item in performed if item["kind"] in {"kick", "snare"}], 0.05),
        280,
    )
    combined = melody_rows + bass_rows + drum_rows
    combined.sort(key=lambda item: (item["t"], item["kind"]))
    return combined


def analysis_from_midi(
    path: str | Path,
    station_duration: float,
    title: str,
    artist: str,
) -> dict[str, Any] | None:
    """Stretch the score onto ``station_duration`` seconds. None if it will not parse."""
    score = read_score(path)
    if score is None:
        return None
    native = float(score["duration"])
    target = float(station_duration) if station_duration and station_duration >= 45 else native
    scale = target / native if native else 1.0
    sections = _sections(score["onsets"], native)
    for section in sections:
        section["start"] = round(section["start"] * scale, 4)
        section["end"] = round(min(target, section["end"] * scale), 4)
    if sections:
        sections[0]["start"] = 0.0
        sections[-1]["end"] = round(target, 4)
    bpm = float(score["bpm"])
    beats = [round(t * scale, 4) for t in score["beats"] if t * scale < target - 0.01]
    notes = perform(list(score.get("notes") or []), scale, target)
    holds = {
        (round(t * scale, 4), pitch): round((end - t) * scale, 4)
        for t, pitch, end in score.get("holds", [])
    }
    for note in notes:
        hold = holds.get((note["t"], note.get("pitch")))
        if hold:
            note["hold"] = hold
    return {
        "key_changes": [t * scale for t in score.get("key_changes", [])],
        "confidence": 0.86,
        "native_duration": native,
        "partial": False,
        "recording": {
            "title": title,
            "artist": artist,
            "duration": round(target, 4),
            "source": str(path),
        },
        "tempo": {"bpm": round(bpm, 2), "confidence": 0.8},
        "meter": {"beats_per_bar": 4, "confidence": 0.5},
        "key": {"tonic": "C", "mode": "major", "confidence": 0.2},
        "beats": beats,
        "downbeats": beats[::4],
        "sections": sections,
        "notes": notes,
    }
