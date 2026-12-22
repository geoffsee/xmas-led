"""Offline music slice: analysis, compile, clock, and show installation."""

from __future__ import annotations

import struct
import tempfile
import unittest
import wave
from pathlib import Path

from effects import MODE_CATEGORY, MODES, fresh_fx, render_effect
from music.adapt import from_song_analysis
from music.analyze import analyze_wav
from music.auto import adopt_station_track, duration_seconds, template_analysis
from music.breaks import is_break_title, song_ended
from music.catalog import Catalog
from music.clock import resolve_playhead
from music.compile import compile_analysis, validate_program
from music.contract import normalize_analysis
from music.director import classify, effect_for, tick_supervisor
from music.follow import features_from_pcm, follow_pcm, pcm_rms
from music.identify import match_show, note_now_playing, slew, title_key
from music.midi import MidiLibrary, analysis_from_midi, compact_title, title_forms
from music.nowplaying import StreamClock, parse_history, parse_icy
from music.scorepaint import paint_notes
from music.show import (
    MusicError,
    activate_show,
    apply_music_action,
    fresh_clock,
    fresh_music,
    note_manual_control,
    ports_for_frame,
    seek_transport,
)
from music.source import BREEZE, ffmpeg_pcm_command
from music.tempo import TempoTracker, pulse_ratio


def _arrangement() -> dict:
    return {
        "playing": False,
        "loop": True,
        "t0": None,
        "offset": 0.0,
        "clips": [],
        "events": [],
        "sections": [],
        "clock": fresh_clock(),
    }


def _click_wav(path: Path) -> None:
    rate = 22050
    seconds = 8
    import math
    import struct

    frames = []
    interval = 0.5
    for index in range(rate * seconds):
        t = index / rate
        phase = t % interval
        click = 0.0
        if phase < 0.008:
            click = math.sin(2 * math.pi * 880 * phase) * (1 - phase / 0.008)
        gain = 0.95 if 4.0 <= t < 6.0 else 0.35
        sample = max(-1.0, min(1.0, click * gain))
        frames.append(int(sample * 32767))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack("<" + "h" * len(frames), *frames))


class ContractTests(unittest.TestCase):
    def test_partial_document_survives(self):
        doc = normalize_analysis({"tempo": {"bpm": 100}, "recording": {"title": "Quiet"}})
        self.assertEqual(doc["version"], 1)
        self.assertTrue(doc["partial"])
        self.assertEqual(doc["recording"]["title"], "Quiet")
        self.assertEqual(doc["beats"], [])

    def test_song_analysis_foundation(self):
        beats = [round(0.5 * i, 4) for i in range(16)]
        foundation = {
            "beat_times": beats,
            "downbeat_times": beats[::4],
            "beats_per_bar": 4,
            "pulse_bpm": 120,
            "key_top2": [["C major", 0.62], ["A minor", 0.2]],
            "audio": "example.wav",
        }
        sections = [
            {"start": 0, "end": 4, "label": "Verse"},
            {"start": 4, "end": 8, "label": "Chorus"},
        ]
        chords = {"cells": [{"t0": 0.0, "chord": "C"}, {"t0": 2.0, "chord": "G"}]}
        doc = from_song_analysis(
            foundation, sections=sections, chords=chords, title="Example", artist="Band"
        )
        self.assertFalse(doc["partial"])
        self.assertEqual(doc["tempo"]["bpm"], 120)
        self.assertEqual(doc["key"]["mode"], "major")
        self.assertEqual(doc["key"]["tonic"], "C")
        self.assertEqual(doc["chords"][0]["name"], "C")
        self.assertEqual(doc["sections"][1]["role"], "chorus")
        self.assertEqual(len(doc["downbeats"]), 4)


class CompileTests(unittest.TestCase):
    def test_sections_become_two_lanes_and_short_accents(self):
        analysis = {
            "partial": False,
            "confidence": 0.9,
            "recording": {"title": "Carol", "artist": "Band", "duration": 8, "source": ""},
            "tempo": {"bpm": 120, "confidence": 0.9},
            "meter": {"beats_per_bar": 4, "confidence": 0.8},
            "key": {"tonic": "C", "mode": "major", "confidence": 0.7},
            "beats": [i * 0.5 for i in range(16)],
            "downbeats": [0, 2, 4, 6],
            "sections": [
                {"start": 0, "end": 4, "label": "Verse", "role": "verse"},
                {"start": 4, "end": 8, "label": "Chorus", "role": "chorus"},
            ],
        }
        show = compile_analysis(analysis)
        self.assertFalse(validate_program(show["clips"], show["events"]))
        ports = {clip["port"] for clip in show["clips"]}
        self.assertEqual(ports, {"1", "2"})
        chorus = [clip for clip in show["clips"] if clip["start"] == 4]
        self.assertTrue(chorus)
        self.assertTrue(all(clip["mode"] == "counterrotate" for clip in chorus))
        self.assertTrue(show["events"])
        self.assertTrue(all(event["duration"] < 1 for event in show["events"]))
        self.assertTrue(all(event["start"] >= 4 for event in show["events"]))
        for clip in show["clips"]:
            self.assertLessEqual(max(clip["color"]), 200)

    def test_rejects_overlapping_agent_clips(self):
        clips = [
            {"id": "a", "mode": "candle", "port": "1", "start": 0, "duration": 5},
            {"id": "b", "mode": "aurora", "port": "1", "start": 2, "duration": 5},
        ]
        errors = validate_program(clips, [])
        self.assertTrue(errors)


class ClockTests(unittest.TestCase):
    def test_external_seek_pause_and_rate(self):
        arr = _arrangement()
        arr["clips"] = [
            {"id": "a", "mode": "candle", "port": "1", "start": 0, "duration": 10},
            {"id": "b", "mode": "candle", "port": "2", "start": 0, "duration": 10},
        ]
        arr["clock"]["source"] = "external"
        arr["playing"] = True
        arr["clock"]["position"] = 3
        arr["clock"]["updated_at"] = 100
        arr["clock"]["rate"] = 1
        self.assertAlmostEqual(resolve_playhead(arr, 100), 3)
        self.assertAlmostEqual(resolve_playhead(arr, 102.5), 5.5)
        target = seek_transport(arr, 7, 110)
        self.assertEqual(target, 7)
        self.assertAlmostEqual(resolve_playhead(arr, 110), 7)
        self.assertAlmostEqual(resolve_playhead(arr, 111), 8)
        note_manual_control(fresh_music(), arr, 111.25)
        self.assertFalse(arr["playing"])
        self.assertAlmostEqual(arr["offset"], 8.25)
        self.assertAlmostEqual(resolve_playhead(arr, 200), 8.25)

    def test_measured_clock_stops_extrapolating(self):
        arr = _arrangement()
        arr["clips"] = [{"id": "a", "mode": "candle", "port": "1", "start": 0, "duration": 30}]
        arr["playing"] = True
        arr["loop"] = False
        arr["clock"].update(
            {
                "source": "external",
                "follow": "measured",
                "position": 4,
                "updated_at": 0,
                "hold_s": 2,
            }
        )
        self.assertAlmostEqual(resolve_playhead(arr, 10), 6)


class ShowTests(unittest.TestCase):
    def test_activate_seeks_and_manual_wins(self):
        analysis = {
            "recording": {"title": "Carol", "duration": 8},
            "tempo": {"bpm": 120, "confidence": 1},
            "key": {"tonic": "A", "mode": "minor", "confidence": 0.5},
            "beats": [i * 0.5 for i in range(16)],
            "downbeats": [0, 2, 4, 6],
            "sections": [
                {"start": 0, "end": 4, "label": "Verse"},
                {"start": 4, "end": 8, "label": "Chorus"},
            ],
            "partial": False,
            "confidence": 0.8,
        }
        arr = _arrangement()
        music = fresh_music()
        activate_show(arr, music, {"show": {"analysis": analysis}, "position": 4}, 50, MODES)
        self.assertTrue(arr["playing"])
        self.assertEqual(arr["clock"]["source"], "external")
        self.assertFalse(arr["loop"])
        self.assertAlmostEqual(resolve_playhead(arr, 50), 4)
        plan = ports_for_frame(
            manual_mode="candycane",
            base_speed=1,
            playhead=4,
            playing=True,
            loop=False,
            clips=arr["clips"],
            events=arr["events"],
            clock_source="external",
            override_mode=None,
            override_speed=None,
        )
        self.assertEqual(plan["1"]["mode"], "counterrotate")
        self.assertEqual(plan["1"]["effect_time"], 4)
        self.assertGreater(plan["1"]["speed"], 1)
        verse = ports_for_frame(
            manual_mode="candycane",
            base_speed=1,
            playhead=1,
            playing=True,
            loop=False,
            clips=arr["clips"],
            events=arr["events"],
            clock_source="internal",
            override_mode=None,
            override_speed=None,
        )
        self.assertIsNone(verse["1"]["effect_time"])
        self.assertNotEqual(verse["1"]["mode"], plan["1"]["mode"])
        frame = render_effect(
            plan["1"]["mode"], 12, 4, plan["1"]["speed"], 0, plan["1"]["color"], fx=fresh_fx()
        )
        self.assertEqual(len(frame), 12)
        note_manual_control(music, arr, 51)
        self.assertTrue(music["manual_hold"])
        self.assertFalse(music["autonomous"])
        self.assertFalse(arr["playing"])

    def test_bad_show_does_not_raise_a_generic_error_type(self):
        with self.assertRaises(MusicError):
            activate_show(_arrangement(), fresh_music(), {"show": {"clips": []}}, 0, MODES)


class DirectorTests(unittest.TestCase):
    def test_hysteresis_and_manual_hold(self):
        self.assertEqual(
            classify({"rms": 0.01, "silence": True}, has_show=False, confidence=0), "ambient"
        )
        self.assertEqual(
            classify({"rms": 0.4, "speech": True}, has_show=False, confidence=0), "ambient"
        )
        self.assertEqual(
            classify({"rms": 0.5, "onset": 1}, has_show=False, confidence=0), "reactive"
        )
        self.assertEqual(classify(None, has_show=True, confidence=0.9), "choreographed")
        music = fresh_music()
        music["autonomous"] = True
        music["recording_id"] = "abc"
        arr = _arrangement()
        arr["clips"] = [{"id": "a", "mode": "candle", "port": "1", "start": 0, "duration": 10}]
        arr["playing"] = True
        arr["clock"]["source"] = "external"
        arr["clock"]["confidence"] = 0.1
        arr["clock"]["updated_at"] = 0
        for moment in (1, 2, 3):
            tick_supervisor(music, arr, moment)
        self.assertEqual(music["operating_mode"], "ambient")
        self.assertFalse(arr["playing"])
        self.assertTrue(music["suspended"])
        music["manual_hold"] = True
        music["override_mode"] = "chase"
        tick_supervisor(music, arr, 4)
        self.assertIsNone(music["override_mode"])

    def test_a_station_show_survives_speech_and_a_finished_template(self):
        music = fresh_music()
        music["autonomous"] = True
        music["station_show"] = True
        music["features"] = {"rms": 0.5, "speech": True, "onset": 0.2}
        arr = _arrangement()
        arr["clips"] = [{"id": "a", "mode": "candycane", "port": "1", "start": 0, "duration": 30}]
        arr["playing"] = False
        arr["clock"]["source"] = "external"
        arr["clock"]["confidence"] = 0.2
        music["suspended"] = True
        for moment in (1, 2, 3):
            tick_supervisor(music, arr, moment)
        self.assertEqual(music["operating_mode"], "choreographed")
        self.assertIsNone(music["override_mode"])
        self.assertTrue(arr["playing"])
        music["finished"] = True
        tick_supervisor(music, arr, 4)
        self.assertTrue(music["on_break"])
        self.assertEqual(music["override_mode"], "candycane")
        self.assertFalse(arr["playing"])
        self.assertNotEqual(effect_for("ambient", {"silence": True}), "candle")
        self.assertNotEqual(effect_for("reactive", {"rms": 0.1}), "twinkle")


class AnalyzeTests(unittest.TestCase):
    def test_click_track_compiles_a_playable_show(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "clicks.wav"
            _click_wav(path)
            analysis = analyze_wav(path, title="Clicks", artist="Test")
            self.assertGreater(len(analysis["beats"]), 8)
            self.assertAlmostEqual(analysis["tempo"]["bpm"], 120, delta=5)
            show = compile_analysis(analysis)
            self.assertFalse(validate_program(show["clips"], show["events"]))
            self.assertTrue(any(clip["mode"] == "counterrotate" for clip in show["clips"]))
            self.assertTrue(any(event["duration"] < 1 for event in show["events"]))
            catalog = Catalog(Path(folder) / "shows")
            catalog.save(show["recording_id"], show)
            self.assertEqual(catalog.load(show["recording_id"])["title"], "Clicks")


class SourceTests(unittest.TestCase):
    def test_breeze_stream_command_is_pcm_and_does_not_open_the_network(self):
        self.assertIn("4900", BREEZE["stream"])
        command = ffmpeg_pcm_command(BREEZE["stream"])
        self.assertRegex(Path(command[0]).name, r"^ffmpeg(?:-[\w.-]+)?(?:\.exe)?$")
        self.assertIn("pipe:1", command)
        self.assertIn(BREEZE["stream"], command)
        self.assertIn("Mozilla/5.0", command)
        self.assertIn("https://www.iheart.com/", command)

    def test_pcm_rms_of_silence(self):
        self.assertEqual(pcm_rms(b"\x00\x00" * 16, 1, 2), 0.0)

    def test_stream_reader_publishes_features_without_claiming_a_recording(self):
        payload = (b"\x00\x10" * 200) + b""
        chunks = [payload]

        def read(size: int) -> bytes:
            return chunks.pop(0) if chunks else b""

        seen = []

        class Control:
            def stopped(self):
                return False

            def wait(self, seconds):
                return None

        follow_pcm(read, Control(), lambda *args: seen.append(args), chunk_seconds=0.01)
        self.assertEqual(len(seen), 2)
        features = seen[0][1]
        self.assertIn("rms", features)
        self.assertLess(seen[0][2], 0.5)

    def test_speech_like_audio_is_flagged(self):
        # Alternating full-scale samples have a high zero-crossing rate.
        raw = b"\xff\x7f\x00\x80" * 400
        features = features_from_pcm(raw)
        self.assertTrue(features["speech"])
        self.assertEqual(classify(features, has_show=False, confidence=0.0), "ambient")

    def test_title_match_and_bounded_slew(self):
        self.assertEqual(title_key("The Band", "Song!"), "thebandsong")
        with tempfile.TemporaryDirectory() as folder:
            catalog = Catalog(folder)
            catalog.save(
                "rec1",
                {"recording_id": "rec1", "artist": "The Band", "title": "Song"},
            )
            found = match_show(catalog, "the band", "song")
            self.assertEqual(found["recording_id"], "rec1")
        self.assertEqual(slew(10.0, 12.0), 10.35)
        self.assertEqual(slew(10.0, 10.1), 10.1)

    def test_embedded_titles_override_late_history_and_repeated_tags(self):
        clock = StreamClock()
        old = parse_icy(
            b"""StreamTitle='Andy Williams - text="Happy Holiday" song_spot="M" TPID="7" length="00:02:34" ';"""
        )
        self.assertEqual(old["artist"], "Andy Williams")
        self.assertEqual(old["duration"], 154)
        history = {"track_id": "7", "elapsed": 101}
        self.assertTrue(clock.observe(old, 100, history))
        self.assertEqual(clock.current(102)["elapsed"], 72)
        self.assertFalse(clock.observe(None, 104))
        spot = parse_icy(b'text="Listener" song_spot="T"')
        self.assertTrue(is_break_title(spot["title"]))
        clock.observe(spot, 105)
        song = parse_icy(
            b"""StreamTitle='Anne Murray - text="Winter Wonderland" song_spot="M" TPID="8" length="00:02:55" ';"""
        )
        self.assertTrue(clock.observe(song, 110, history))
        self.assertFalse(clock.observe(song, 114, history))
        self.assertEqual(clock.current(115)["elapsed"], 5)
        self.assertEqual(clock.current(115)["track_id"], "8")
        self.assertIsNone(clock.current(130))
        self.assertIsNone(parse_icy(b"garbage"))
        extra = parse_icy(
            b"""StreamTitle='title="This Christmas",artist="CHRISTINA AGUILERA",url="song_spot="F" TPID="10470421" length="00:03:59""';"""
        )
        self.assertEqual(
            extra,
            {
                "title": "This Christmas",
                "artist": "CHRISTINA AGUILERA",
                "track_id": "10470421",
                "station_music": False,
                "duration": 239,
            },
        )

    def test_track_history_names_the_song_without_aligning_the_clock(self):
        track = parse_history(
            {
                "data": [
                    {
                        "trackId": 7,
                        "title": "Song",
                        "artist": "The Band",
                        "startTime": 1_000,
                        "trackDuration": 180,
                    }
                ]
            },
            now=1_040,
        )
        self.assertEqual(track["elapsed"], 40.0)
        music = fresh_music()
        arrangement = _arrangement()
        with tempfile.TemporaryDirectory() as folder:
            catalog = Catalog(folder)
            catalog.save("rec1", {"recording_id": "rec1", "artist": "The Band", "title": "Song"})
            note_now_playing(music, track, catalog)
        self.assertEqual(music["prepared_id"], "rec1")
        self.assertFalse(music["aligned"])
        apply_music_action(arrangement, music, {"action": "listen"}, 0.0, MODES)
        self.assertTrue(music["autonomous"])
        self.assertEqual(music["source_kind"], "stream")
        self.assertEqual(music["operating_mode"], "reactive")

    def test_a_spot_and_a_finished_row_hold_a_break(self):
        self.assertTrue(is_break_title("Commercial", ""))
        self.assertTrue(is_break_title("WNOH", ""))
        self.assertFalse(is_break_title("Commercial Free Christmas", "The Breeze"))
        self.assertFalse(is_break_title("I Saw Mommy Kissing Santa Claus", "The Jackson 5"))
        self.assertTrue(song_ended({"elapsed": 190, "duration": 179}))
        self.assertFalse(song_ended({"elapsed": 40, "duration": 180}))
        music = fresh_music()
        music["autonomous"] = True
        arrangement = _arrangement()
        spot = {"title": "Commercial", "artist": "", "track_id": "ad", "duration": 30, "elapsed": 2}
        self.assertTrue(adopt_station_track(music, arrangement, spot, None, 3.0, MODES))
        self.assertTrue(music["on_break"])
        self.assertEqual(arrangement["clips"], [])
        self.assertEqual(music["override_mode"], "candycane")

    def test_heard_tempo_settles_near_the_click(self):
        self.assertEqual(pulse_ratio(100, 200), 1.0)
        self.assertAlmostEqual(pulse_ratio(100, 130), 1.3, delta=0.01)
        self.assertEqual(pulse_ratio(None, 120), 1.0)
        rate = 22050
        seconds = 8
        frames = [0] * (rate * seconds)
        step = int(rate * 0.5)
        for start in range(0, len(frames), step):
            for offset in range(min(160, len(frames) - start)):
                frames[start + offset] = int(20000 * (1 - offset / 160))
        raw = struct.pack("<" + "h" * len(frames), *frames)
        tracker = TempoTracker()
        hop = rate // 4 * 2
        for index in range(0, len(raw) - hop + 1, hop):
            tracker.push(raw[index : index + hop], index / 2 / rate, rate)
        self.assertIsNotNone(tracker.bpm)
        self.assertAlmostEqual(tracker.bpm, 120, delta=4)
        self.assertGreaterEqual(tracker.confidence, 0.45)

    def test_a_station_track_loads_a_show_at_the_elapsed_time(self):
        self.assertEqual(duration_seconds(180000), 180.0)
        music = fresh_music()
        music["autonomous"] = True
        arrangement = _arrangement()
        track = {
            "title": "Song",
            "artist": "The Band",
            "track_id": "9",
            "duration": 200,
            "elapsed": 30,
        }
        self.assertTrue(adopt_station_track(music, arrangement, track, None, 10.0, MODES))
        self.assertEqual(music["operating_mode"], "choreographed")
        self.assertGreater(len(arrangement["clips"]), 2)
        self.assertAlmostEqual(arrangement["offset"], 30.0, delta=0.1)
        self.assertFalse(adopt_station_track(music, arrangement, track, None, 12.0, MODES))
        self.assertAlmostEqual(arrangement["offset"], 30.0, delta=0.1)
        over = dict(track, track_id="10", elapsed=400)
        self.assertTrue(adopt_station_track(music, arrangement, over, None, 13.0, MODES))
        self.assertTrue(music["on_break"])
        self.assertFalse(arrangement["playing"])
        self.assertEqual(music["override_mode"], "candycane")

    def test_station_drift_is_bounded_and_preserves_offset(self):
        music = dict(fresh_music(), autonomous=True, source_kind="stream")
        arr = _arrangement()
        arr["clock"]["sync_offset"] = -3.0
        track = {"title": "Song", "track_id": "9", "duration": 200, "elapsed": 30}
        adopt_station_track(music, arr, track, None, 10.0, MODES)
        clips = arr["clips"]
        self.assertAlmostEqual(resolve_playhead(arr, 10), 27)
        for now, elapsed, expected in [(12, 32.1, 29), (14, 35, 31.35), (16, 36, 33)]:
            track["elapsed"] = elapsed
            self.assertFalse(adopt_station_track(music, arr, track, None, now, MODES))
            self.assertAlmostEqual(resolve_playhead(arr, now), expected)
            self.assertIs(arr["clips"], clips)
        apply_music_action(arr, music, {"action": "set_offset", "seconds": 2}, 16, MODES)
        self.assertAlmostEqual(resolve_playhead(arr, 16), 38)
        adopt_station_track(music, arr, dict(track, elapsed=38), None, 18, MODES)
        self.assertAlmostEqual(resolve_playhead(arr, 18), 40)

    def test_station_correction_skips_invalid_samples_and_other_clocks(self):
        music = dict(fresh_music(), autonomous=True)
        arr = _arrangement()
        track = {"title": "Song", "track_id": "9", "duration": 200, "elapsed": 30}
        adopt_station_track(music, arr, track, None, 10, MODES)
        for sample in (None, "bad", -1, float("nan")):
            adopt_station_track(music, arr, dict(track, elapsed=sample), None, 12, MODES)
            self.assertAlmostEqual(resolve_playhead(arr, 12), 32)
        for obj, key, value in (
            (arr, "playing", False),
            (music, "manual_hold", True),
            (music, "station_show", False),
            (arr["clock"], "follow", "measured"),
        ):
            old = obj[key]
            obj[key] = value
            before = arr["clock"].copy()
            adopt_station_track(music, arr, track, None, 12, MODES)
            self.assertEqual(arr["clock"], before)
            obj[key] = old

    def test_a_generated_show_uses_the_board(self):
        analysis = template_analysis(
            {
                "title": "Christmas Canon",
                "artist": "Trans-Siberian Orchestra",
                "duration": 200,
            }
        )
        show = compile_analysis(analysis, allowed_modes=MODES)
        modes = {clip["mode"] for clip in show["clips"]}
        categories = {MODE_CATEGORY[mode] for mode in modes}
        self.assertGreaterEqual(len(modes), 8)
        self.assertGreaterEqual(len(categories), 4)
        self.assertIn("counterrotate", modes)
        self.assertIn("shows", categories)
        verses = [section for section in show["sections"] if section["role"] == "verse"]
        self.assertGreaterEqual(len(verses), 2)
        first = {clip["mode"] for clip in show["clips"] if clip["start"] == verses[0]["start"]}
        second = {clip["mode"] for clip in show["clips"] if clip["start"] == verses[1]["start"]}
        self.assertNotEqual(first, second)


def _varlen(value: int) -> bytes:
    chars = [value & 0x7F]
    value >>= 7
    while value:
        chars.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(chars))


def _write_score(path: Path) -> None:
    """Twenty quarter-notes at 120 BPM. The middle is dense and the ends are sparse."""
    events = [_varlen(0) + bytes([0xFF, 0x51, 0x03, 0x07, 0xA1, 0x20])]
    notes = [0, 96, 1728, 1824]
    tick = 480
    while tick < 1440:
        notes.append(tick)
        tick += 24
    notes.sort()
    last = 0
    for tick in notes:
        events.append(_varlen(tick - last) + bytes([0x90, 60, 80]))
        last = tick
    events.append(_varlen(max(0, 1920 - last)) + bytes([0xFF, 0x2F, 0x00]))
    body = b"".join(events)
    track = b"MTrk" + struct.pack(">I", len(body)) + body
    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, 96)
    path.write_bytes(header + track)


def _write_band(path: Path) -> None:
    """A rising line, a low bass note, a kick, and a snare. Ten seconds at 120 BPM."""
    events = [_varlen(0) + bytes([0xFF, 0x51, 0x03, 0x07, 0xA1, 0x20])]
    notes = [
        (0, 0x90, 36, 100),
        (0, 0x99, 36, 110),
        (96, 0x90, 60, 90),
        (192, 0x90, 64, 90),
        (288, 0x90, 67, 96),
        (384, 0x90, 72, 110),
        (384, 0x99, 38, 120),
        (960, 0x90, 62, 80),
        (1728, 0x99, 36, 100),
    ]
    last = 0
    for tick, status, pitch, velocity in notes:
        events.append(_varlen(tick - last) + bytes([status, pitch, velocity]))
        last = tick
    events.append(_varlen(1920 - last) + bytes([0xFF, 0x2F, 0x00]))
    body = b"".join(events)
    track = b"MTrk" + struct.pack(">I", len(body)) + body
    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, 96)
    path.write_bytes(header + track)


def _brightest(frame: list[tuple[int, int, int]]) -> int:
    return max(range(len(frame)), key=lambda index: sum(frame[index]))


class MidiMatchTests(unittest.TestCase):
    def test_titles_match_the_filename_and_ignore_a_short_word(self):
        self.assertEqual(
            compact_title("It's Beginning To Look A Lot Like Christmas"),
            "itsbeginningtolookalotlikechristmas",
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Silent Night.mid").write_bytes(b"")
            (root / "White Christmas.mid").write_bytes(b"")
            (root / "Presley Blue Christmas.mid").write_bytes(b"")
            (root / "Blue Christmas.mid").write_bytes(b"")
            library = MidiLibrary(root)
            self.assertEqual(library.scan(), 4)
            self.assertEqual(library.match("Anyone", "Silent Night").name, "Silent Night.mid")
            self.assertIsNone(library.match("Anyone", "Night"))
            chosen = library.match("Elvis Presley", "Blue Christmas")
            self.assertEqual(chosen.name, "Presley Blue Christmas.mid")
            (root / "give love on christmas day.mid").write_bytes(b"")
            library.scan()
            self.assertIsNone(library.match("Darlene Love", "Christmas (Baby Please Come Home)"))
            (root / "the most wonderful time of the year.mid").write_bytes(b"")
            library.scan()
            wonderful = library.match("Andy Williams", "It's the Most Wonderful Time of the Year")
            self.assertEqual(wonderful.name, "the most wonderful time of the year.mid")
            self.assertIn(
                "themostwonderfultimeoftheyear",
                title_forms("It's the Most Wonderful Time of the Year"),
            )
            (root / "It's-Beginning-To-Look-A-Lot-Like-Christmas-1.mid").write_bytes(b"")
            library.scan()
            shortened = library.match("Johnny Mathis", "It's Beginning to Look Like Christmas")
            self.assertEqual(shortened.name, "It's-Beginning-To-Look-A-Lot-Like-Christmas-1.mid")
            (root / "Its_-_Its_Beginning_to_Look_a_Lot_Like_Christmas__413299ed.mid").write_bytes(
                b""
            )
            library.scan()
            from music.midi import content_words

            self.assertEqual(
                content_words("It's Beginning to Look Like Christmas"),
                ["beginning", "look", "like", "christmas"],
            )
            hashed = library.match("Johnny Mathis", "It's Beginning to Look Like Christmas")
            self.assertIn("Look", hashed.name)

    def test_a_matched_score_is_stretched_onto_the_station_clock(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Silent Night.mid"
            _write_score(path)
            analysis = analysis_from_midi(path, 160.0, "Silent Night", "Traditional")
            self.assertIsNotNone(analysis)
            self.assertAlmostEqual(analysis["recording"]["duration"], 160.0, delta=0.1)
            self.assertAlmostEqual(analysis["tempo"]["bpm"], 120.0, delta=0.1)
            roles = [section["role"] for section in analysis["sections"]]
            self.assertIn("chorus", roles)
            self.assertEqual(analysis["sections"][0]["start"], 0.0)
            self.assertAlmostEqual(analysis["sections"][-1]["end"], 160.0, delta=0.1)
            library = MidiLibrary(folder)
            library.scan()
            music = fresh_music()
            music["autonomous"] = True
            arrangement = _arrangement()
            track = {
                "title": "Silent Night",
                "artist": "Traditional",
                "track_id": "sn",
                "duration": 160,
                "elapsed": 40,
            }
            self.assertTrue(
                adopt_station_track(music, arrangement, track, None, 5.0, MODES, library)
            )
            self.assertEqual(music["score_file"], "Silent Night.mid")
            self.assertAlmostEqual(arrangement["offset"], 40.0, delta=0.1)
            self.assertAlmostEqual(music["bpm"], 120.0, delta=0.1)
            late = dict(track, track_id="sn-late", elapsed=500)
            music2 = fresh_music()
            music2["autonomous"] = True
            arrangement2 = _arrangement()
            self.assertTrue(
                adopt_station_track(music2, arrangement2, late, None, 6.0, MODES, library)
            )
            self.assertEqual(music2["score_file"], "Silent Night.mid")
            self.assertGreater(arrangement2["offset"], 150)

    def test_the_score_rides_the_helix_and_hits_on_the_drums(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Carol of the Bells.mid"
            _write_band(path)
            analysis = analysis_from_midi(path, 160.0, "Carol of the Bells", "Traditional")
            self.assertIsNotNone(analysis)
            kinds = {note["kind"] for note in analysis["notes"]}
            self.assertEqual(kinds, {"melody", "bass", "kick", "snare"})
            melody = [note for note in analysis["notes"] if note["kind"] == "melody"]
            self.assertGreater(melody[-2]["pos"], melody[0]["pos"])
            show = compile_analysis(analysis)
            self.assertFalse(validate_program(show["clips"], show["events"]))
            starts = [event["start"] for event in show["events"]]
            kick = next(note for note in analysis["notes"] if note["kind"] == "kick")
            snare = next(note for note in analysis["notes"] if note["kind"] == "snare")
            self.assertTrue(any(abs(start - kick["t"]) < 0.05 for start in starts))
            self.assertTrue(any(abs(start - snare["t"]) < 0.05 for start in starts))
            low = [(0, 0, 0)] * 40
            high = [(0, 0, 0)] * 40
            paint_notes(low, show["notes"], melody[0]["t"] + 0.02)
            paint_notes(high, show["notes"], melody[-2]["t"] + 0.02)
            self.assertLess(_brightest(low), _brightest(high))
            library = MidiLibrary(folder)
            library.scan()
            music = fresh_music()
            music["autonomous"] = True
            arrangement = _arrangement()
            track = {
                "title": "Carol of the Bells",
                "artist": "Traditional",
                "track_id": "bells",
                "duration": 160,
                "elapsed": 4,
            }
            self.assertTrue(
                adopt_station_track(music, arrangement, track, None, 5.0, MODES, library)
            )
            self.assertTrue(arrangement["notes"])
            self.assertEqual(music["score_file"], "Carol of the Bells.mid")


if __name__ == "__main__":
    unittest.main()
