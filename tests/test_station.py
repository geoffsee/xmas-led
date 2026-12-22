"""Exercise the station workers offline with a simulated ICY connection."""

import unittest
from unittest.mock import patch

import web_ui
from music.nowplaying import StreamClock, estimate_stream_time, parse_icy
from music.show import fresh_music
from music.source import BREEZE
from tests.test_music import _arrangement


class StationTests(unittest.TestCase):
    def setUp(self):
        self.clock = StreamClock()
        self.song = {
            "title": "Feliz Navidad",
            "artist": "José Feliciano",
            "track_id": "7",
            "duration": 182,
        }
        self.history = dict(self.song, elapsed=756)
        self.music = dict(
            fresh_music(), autonomous=True, source_kind="stream", source_label=BREEZE["stream"]
        )
        self.timeline = _arrangement()
        state = {"music": self.music, "arrangement": self.timeline}
        for name, value in [
            ("_state", state),
            ("_stream_clock", self.clock),
            ("_SHOW_CATALOG", None),
            ("_MIDI_LIBRARY", None),
        ]:
            self.enter_patch(patch.object(web_ui, name, value))
        for name in ("_rotation", "_beat", "_station_wakeup"):
            self.enter_patch(patch.object(web_ui, name))
        self.fetch = self.enter_patch(
            patch.object(web_ui, "fetch_current", return_value=self.history)
        )

    def enter_patch(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def test_stream_filler_during_fm_break_and_recovery(self):
        from radio_sync.clock import position

        filler = parse_icy(b'title="Web song",artist="Band",url="song_spot="F" TPID="7"')
        self.assertEqual(position(web_ui._profile, None, filler, None), (filler, None))
        timing = {"stream_delay_seconds": 20}
        self.assertEqual(position(web_ui._profile, None, filler, timing)[0]["track_id"], "break")
        timing["fm_clock_offset_seconds"] = -10
        row = dict(self.song, elapsed=55)
        self.assertEqual(position(web_ui._profile, row, filler, timing)[0]["elapsed"], 45)
        web_ui._state.update(schedule_active=True, streaming=True)
        with (
            patch.object(web_ui._radio, "enabled", True),
            patch.object(web_ui._radio, "sample", return_value=None),
            patch.object(web_ui.time, "perf_counter", return_value=10),
        ):
            self.clock.observe(filler, 8)
            web_ui._refresh_now_playing()
            self.assertTrue(self.music["on_break"])
            self.assertFalse(self.timeline["playing"])
            song = parse_icy(b'text="Live song" song_spot="M" TPID="7" length="00:03:00"')
            self.assertTrue(self.clock.observe(song, 9))
            web_ui._refresh_now_playing()
            self.assertFalse(self.music["on_break"])
            self.assertEqual(self.music["title"], "Live song")
            self.assertTrue(self.timeline["playing"])

    def test_stale_stream_closes_then_new_tag_resumes_show(self):
        self.clock.observe(self.song, 0)

        def stalled():
            yield None
            yield self.song
            self.fail("Expired duplicate kept the connection alive")

        with (
            patch.object(web_ui, "stream_tags", return_value=stalled()),
            patch.object(web_ui.time, "perf_counter", side_effect=[0, 180, 191]),
        ):
            web_ui._follow_stream_once(self.history)
        with patch.object(web_ui.time, "perf_counter", return_value=192):
            web_ui._refresh_now_playing()
        self.assertTrue(self.music["on_break"])
        self.assertTrue(self.music["meta_error"])
        self.assertIsNone(self.music["station_elapsed"])
        fresh = dict(self.song, track_id="8", title="White Christmas")

        def restored():
            yield parse_icy(b'song_spot="T"')
            yield fresh

        with (
            patch.object(web_ui, "stream_tags", return_value=restored()),
            patch.object(web_ui.time, "perf_counter", return_value=194),
        ):
            web_ui._follow_stream_once(self.history)
            web_ui._refresh_now_playing()
        self.assertEqual(self.music["title"], fresh["title"])
        self.assertFalse(self.music["on_break"])
        self.assertFalse(self.music["meta_error"])
        self.assertTrue(self.timeline["playing"])

    def test_stuck_break_and_empty_connection_are_retried(self):
        self.clock.observe(None, 16)
        self.assertTrue(self.clock.needs_reconnect(16, 0))
        tag = parse_icy(b'title="XMASRECAP",artist="null",url="song_spot="F"')
        self.assertEqual(tag["track_id"], "break")
        self.clock.observe(tag, 17)
        self.clock.observe(tag, 35)
        self.assertTrue(self.clock.needs_reconnect(35, 16))
        self.assertFalse(self.clock.needs_reconnect(36, 35))

    def test_expired_history_cannot_seed_a_new_play(self):
        for age in (None, float("inf"), 756):
            self.assertIsNone(estimate_stream_time(dict(self.history, elapsed=age)))
        self.clock.observe(self.song, 5, self.history)
        self.assertEqual(self.clock.current(6)["elapsed"], 1)
        self.clock.observe(None, 18)
        self.assertFalse(self.clock.needs_reconnect(19, 0))

    def test_history_failure_does_not_override_manual_control(self):
        self.music["manual_hold"] = True
        self.fetch.side_effect = TimeoutError("offline")
        web_ui._refresh_now_playing()
        self.assertEqual(self.music["meta_error"], "offline")
        self.assertFalse(self.music["on_break"])
        self.assertTrue(self.music["manual_hold"])

    def test_fm_uses_history_and_releases_to_stream_on_expiry(self):
        web_ui._state.update(schedule_active=True, streaming=True)
        reading = {
            "station": "WNOH",
            "frequency_mhz": 105.3,
            "confidence": 0.8,
            "measured_at": 950,
            "stream_delay_seconds": 45,
            "fm_clock_offset_seconds": -3,
            "valid_for_seconds": 3600,
        }
        self.clock.observe(self.song, 10)
        self.clock.observe(None, 31)
        self.fetch.return_value = dict(self.song, elapsed=70)
        with (
            patch.object(web_ui._radio, "reading", reading),
            patch.object(web_ui._radio, "enabled", True),
            patch.object(web_ui.time, "time", return_value=1000),
            patch.object(web_ui.time, "perf_counter", return_value=32),
        ):
            web_ui._refresh_now_playing()
            self.assertEqual(self.music["station_elapsed"], 67)
            self.assertEqual(self.timeline["clock"]["position"], 67)
            reading["measured_at"] = -2600
            web_ui._refresh_now_playing()
            self.assertIsNone(self.music["fm_timing"])
            self.assertEqual(self.timeline["clock"]["position"], 22)

    def test_fm_rejects_unreliable_readings_and_out_of_song_positions(self):
        from radio_sync import clock as fm

        reading = {
            "station": "WNOH",
            "frequency_mhz": 105.3,
            "confidence": 0.8,
            "measured_at": 950,
            "stream_delay_seconds": 45,
            "fm_clock_offset_seconds": -3,
            "valid_for_seconds": 3600,
        }
        cached = fm.verified(reading, 1000, web_ui._profile)
        self.assertEqual(fm.verified(cached, 1020, web_ui._profile), reading)
        self.assertIsNone(fm.verified(cached, 4550, web_ui._profile))
        for override in (
            {"measured_at": 1001},
            {"frequency_mhz": 104.5},
            {"confidence": 0.18},
            {"valid_for_seconds": 99999},
            {"fm_clock_offset_seconds": float("nan")},
            {"stream_delay_seconds": "45"},
        ):
            self.assertIsNone(fm.verified(reading | override, 1000, web_ui._profile))
        for age in (1, 200):
            self.assertEqual(fm.on_air(dict(self.song, elapsed=age), reading)["track_id"], "break")

    def test_fm_uses_only_observed_broadcast_transitions_before_late_history(self):
        from radio_sync.clock import on_air

        timing = {"fm_clock_offset_seconds": -2, "stream_delay_seconds": 32}
        current = dict(self.song, elapsed=4, station_music=True, observed_transition=True)
        old = dict(self.history, track_id="old")
        self.assertEqual(on_air(old, timing, current)["elapsed"], 36)
        for key in ("station_music", "observed_transition"):
            self.assertEqual(
                on_air(old, timing, dict(current, **{key: False}))["track_id"], "break"
            )
        self.assertEqual(on_air(dict(old, elapsed=12), timing, current)["track_id"], "old")
