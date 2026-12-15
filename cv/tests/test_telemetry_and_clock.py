"""Unit tests for match clock formatting and telemetry JSON writer."""

import json
import tempfile
import unittest
from pathlib import Path

from cv.distance_scorebug import (
    format_match_clock,
    normalize_match_info,
    write_telemetry_json,
    ScorebugRenderer,
)
import numpy as np


class TestFormatMatchClock(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(format_match_clock(0, 0), "00:00")

    def test_offset_plus_video(self):
        self.assertEqual(format_match_clock(65, 12.4), "01:17")
        self.assertEqual(format_match_clock(2700, 5), "45:05")

    def test_negative_clamped(self):
        self.assertEqual(format_match_clock(-10, 0), "00:00")

    def test_floor_fractional_seconds(self):
        self.assertEqual(format_match_clock(0, 59.9), "00:59")
        self.assertEqual(format_match_clock(0, 60.1), "01:00")


class TestNormalizeMatchInfo(unittest.TestCase):
    def test_defaults(self):
        info = normalize_match_info(None)
        self.assertEqual(info["home_short"], "HOME")
        self.assertEqual(info["away_short"], "AWAY")
        self.assertEqual(info["period"], "1H")
        self.assertEqual(info["clock_offset_s"], 0)

    def test_short_name_clamp(self):
        info = normalize_match_info({"home_short": "arsenal", "away_short": "city"})
        self.assertEqual(info["home_short"], "ARSE")
        self.assertEqual(info["away_short"], "CITY")

    def test_period_aliases(self):
        self.assertEqual(normalize_match_info({"period": "2"})["period"], "2H")
        self.assertEqual(normalize_match_info({"period": "1st"})["period"], "1H")

    def test_home_name_away_name_aliases(self):
        info = normalize_match_info({"home_name": "arsenal", "away_name": "city"})
        self.assertEqual(info["home_short"], "ARSE")
        self.assertEqual(info["away_short"], "CITY")
        # Explicit *_short wins over *_name
        info2 = normalize_match_info({"home_short": "FCB", "home_name": "XXXX", "away_name": "RMA"})
        self.assertEqual(info2["home_short"], "FCB")
        self.assertEqual(info2["away_short"], "RMA")


class TestWriteTelemetryJson(unittest.TestCase):
    def test_compact_and_filters_short_tracks(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "telem.json"
            tracks = {
                7: [[i, 10.12, 20.34, 30.56, 80.78, i * 0.15, 5.55] for i in range(40)],
                9: [[0, 1, 2, 3, 4, 0.0, 0.0]],  # < 1s at 30fps
            }
            out = write_telemetry_json(
                path,
                fps=30.0,
                width=1280,
                height=720,
                target_track_id=7,
                tracks=tracks,
                estimated=True,
                min_duration_s=1.0,
            )
            self.assertTrue(out.exists())
            data = json.loads(out.read_text())
            self.assertEqual(data["fps"], 30.0)
            self.assertEqual(data["width"], 1280)
            self.assertEqual(data["height"], 720)
            self.assertEqual(data["target_track_id"], 7)
            self.assertTrue(data["estimated"])
            self.assertIn("7", data["tracks"])
            self.assertNotIn("9", data["tracks"])
            row = data["tracks"]["7"][0]
            # Rounded to 1 decimal
            self.assertEqual(row[1], 10.1)
            self.assertEqual(row[5], 0.0)
            self.assertEqual(row[6], 5.5)  # round(5.55, 1) → 5.5 (banker's rounding)
            # Compact JSON (no indent)
            raw = out.read_text()
            self.assertNotIn("\n  ", raw)

    def test_none_speed_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "t.json"
            tracks = {1: [[i, 1, 2, 3, 4, 0.0, None] for i in range(35)]}
            write_telemetry_json(path, fps=30, width=100, height=100, target_track_id=1, tracks=tracks)
            data = json.loads(path.read_text())
            self.assertIsNone(data["tracks"]["1"][0][6])


class TestBroadcastRendererSmoke(unittest.TestCase):
    def test_render_bottom_bar_and_card(self):
        frame = np.full((720, 1280, 3), (40, 120, 40), dtype=np.uint8)
        renderer = ScorebugRenderer(
            1280,
            720,
            estimated=True,
            match_info={"home_short": "FCB", "away_short": "RMA", "home_score": 1, "period": "1H"},
        )
        out = renderer.render(
            frame,
            "Player 7",
            12.3,
            3.2,
            video_time_s=65.0,
            telemetry_bbox=(600, 200, 700, 450),
        )
        self.assertEqual(out.shape, frame.shape)
        self.assertTrue(np.any(out != frame))


if __name__ == "__main__":
    unittest.main()
