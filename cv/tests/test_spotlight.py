"""Unit tests for Trace-style PlayerFocus spotlight helpers."""

import unittest
import numpy as np
import cv2
import tempfile
from pathlib import Path
import shutil
import subprocess

from cv.spotlight import (
    PlayerCamState,
    SpotlightOptions,
    apply_playercam_crop,
    compare_jersey_histograms,
    compute_playercam_crop,
    draw_player_name_label,
    draw_spotlight_ring,
    extract_jersey_histogram,
    foot_ellipse_from_bbox,
    proximity_score,
    reacquisition_score,
    suggest_highlights,
    trim_highlight_clip,
)


class TestJerseyHistogramReacq(unittest.TestCase):
    def test_extract_and_compare_identical(self):
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        frame[40:100, 60:120] = (30, 60, 200)  # red-ish jersey (BGR)
        hist = extract_jersey_histogram(frame, (60, 40, 120, 160))
        self.assertIsNotNone(hist)
        self.assertAlmostEqual(float(hist.sum()), 1.0, places=5)
        self.assertGreaterEqual(compare_jersey_histograms(hist, hist), 0.99)

    def test_different_colours_lower_score(self):
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        frame[40:100, 60:120] = (200, 40, 40)
        red = extract_jersey_histogram(frame, (60, 40, 120, 160))
        frame[40:100, 60:120] = (40, 200, 40)
        green = extract_jersey_histogram(frame, (60, 40, 120, 160))
        self.assertLess(compare_jersey_histograms(red, green), 0.85)

    def test_proximity_and_reacquisition_score(self):
        last = (100, 100, 140, 200)
        near = (105, 102, 145, 202)
        far = (400, 100, 440, 200)
        self.assertGreater(proximity_score(near, last), 0.7)
        self.assertEqual(proximity_score(far, last), 0.0)
        score = reacquisition_score(near, last, None, None)
        self.assertGreater(score, 0.4)


class TestPlayerCamZoom(unittest.TestCase):
    def test_damped_crop_keeps_player_framed(self):
        bbox = (400, 200, 480, 400)
        crop, state = compute_playercam_crop(bbox, 1280, 720, None, target_zoom=2.0, damping=1.0)
        x1, y1, x2, y2 = crop
        self.assertEqual((x2 - x1) % 2, 0)
        self.assertEqual((y2 - y1) % 2, 0)
        self.assertLess(x2 - x1, 1280)  # zoomed in
        # Player centre should lie inside crop
        cx, cy = 440, 300
        self.assertLessEqual(x1, cx)
        self.assertGreaterEqual(x2, cx)
        self.assertLessEqual(y1, cy)
        self.assertGreaterEqual(y2, cy)
        self.assertTrue(state.initialized)

    def test_damping_smooths_jump(self):
        state = PlayerCamState()
        b1 = (100, 100, 160, 220)
        crop1, state = compute_playercam_crop(b1, 1280, 720, state, damping=0.2)
        b2 = (900, 400, 960, 520)
        crop2, state = compute_playercam_crop(b2, 1280, 720, state, damping=0.2)
        # After one low-damping step, crop centre shouldn't teleport to the new player
        c1 = ((crop1[0] + crop1[2]) / 2, (crop1[1] + crop1[3]) / 2)
        c2 = ((crop2[0] + crop2[2]) / 2, (crop2[1] + crop2[3]) / 2)
        jump = abs(c2[0] - c1[0])
        target_jump = abs(930 - 130)
        self.assertLess(jump, target_jump * 0.5)

    def test_lost_bbox_widens_toward_full_frame(self):
        state = PlayerCamState(cx=640, cy=360, zoom=2.5, initialized=True)
        crop, state2 = compute_playercam_crop(None, 1280, 720, state, lost_zoom_decay=0.5, damping=1.0)
        self.assertLess(state2.zoom, 2.5)
        self.assertGreaterEqual(crop[2] - crop[0], int(1280 / 2.5) - 2)

    def test_apply_crop_preserves_shape(self):
        frame = np.random.randint(0, 255, (240, 320, 3), dtype=np.uint8)
        out = apply_playercam_crop(frame, (40, 30, 200, 180))
        self.assertEqual(out.shape, frame.shape)


class TestSpotlightRendering(unittest.TestCase):
    def test_foot_ellipse_at_bottom(self):
        center, axes = foot_ellipse_from_bbox((100, 50, 160, 200))
        self.assertGreater(center[1], 150)  # near feet
        self.assertGreater(axes[0], axes[1])  # wide ellipse

    def test_draw_ring_and_label_mutate_frame(self):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        before = frame.copy()
        draw_spotlight_ring(frame, (280, 120, 360, 280))
        self.assertFalse(np.array_equal(frame, before))
        before2 = frame.copy()
        draw_player_name_label(frame, (280, 120, 360, 280), "#10 Silva")
        self.assertFalse(np.array_equal(frame, before2))


class TestHighlightSuggestionsAndTrim(unittest.TestCase):
    def test_suggest_highlights_from_fast_motion(self):
        frames = []
        # Slow then sprint
        for i in range(60):
            x = 100 + i * (8 if 20 <= i < 35 else 1)
            frames.append({
                "frame": i,
                "t": i / 30.0,
                "bbox": [x, 100, x + 40, 200],
                "state": "tracked",
                "confidence": 0.9,
            })
        sug = suggest_highlights(frames, fps=30.0, top_k=3)
        self.assertGreaterEqual(len(sug), 1)
        self.assertTrue(all(s.end_t > s.start_t for s in sug))
        self.assertTrue(any(s.kind in ("sprint", "high_speed") for s in sug))

    def test_spotlight_options_roundtrip(self):
        opts = SpotlightOptions(playercam=True, scorebug=True, player_name="Ada", model="yolo11s.pt")
        again = SpotlightOptions.from_dict(opts.to_dict())
        self.assertTrue(again.playercam)
        self.assertTrue(again.scorebug)
        self.assertEqual(again.player_name, "Ada")
        self.assertEqual(again.model, "yolo11s.pt")

    def test_trim_highlight_clip_h264(self):
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe required")
        tmp = Path(tempfile.mkdtemp())
        try:
            src = tmp / "src.mp4"
            dest = tmp / "clip.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi",
                 "-i", "testsrc=duration=4:size=320x240:rate=10",
                 "-pix_fmt", "yuv420p", "-c:v", "libx264", str(src)],
                check=True,
            )
            trim_highlight_clip(str(src), str(dest), 0.5, 2.0)
            self.assertTrue(dest.is_file())
            probe = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_name,pix_fmt", "-of", "default=noprint_wrappers=1",
                 str(dest)],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("codec_name=h264", probe.stdout)
            self.assertIn("pix_fmt=yuv420p", probe.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestTargetLockOnWithColour(unittest.TestCase):
    """Single-player lock-on via TargetTracker + jersey hist re-acq."""

    def test_resolve_click_bbox_and_reacquire_by_colour(self):
        from cv.target_tracking import TargetSpec, TargetTracker

        hist_a = np.zeros(16 * 16, dtype=np.float64)
        hist_a[10] = 1.0
        hist_b = np.zeros(16 * 16, dtype=np.float64)
        hist_b[200] = 1.0

        detections = []
        for f in range(0, 40):
            # Target track 1 present frames 0-9, then drops, reappears as track 7 at frame 20
            if f < 10:
                detections.append({
                    "frame": f, "timestamp": f / 30.0, "track_id": 1, "class": "player",
                    "bbox_x1": 100, "bbox_y1": 100, "bbox_x2": 140, "bbox_y2": 200,
                    "confidence": 0.9, "team": 0,
                })
            if f >= 20:
                detections.append({
                    "frame": f, "timestamp": f / 30.0, "track_id": 7, "class": "player",
                    "bbox_x1": 110, "bbox_y1": 105, "bbox_x2": 150, "bbox_y2": 205,
                    "confidence": 0.85, "team": 0,
                })
                detections.append({
                    "frame": f, "timestamp": f / 30.0, "track_id": 9, "class": "player",
                    "bbox_x1": 500, "bbox_y1": 100, "bbox_x2": 540, "bbox_y2": 200,
                    "confidence": 0.9, "team": 1,
                })

        tracker = TargetTracker(fps=30.0, occlusion_max_frames=15, reacq_min_score=0.35)
        ok, err = tracker.resolve_target(
            TargetSpec(target_frame=0, target_bbox=(100, 100, 140, 200)),
            detections,
            jersey_hist_map={1: hist_a},
        )
        self.assertTrue(ok, err)
        tracker.target_jersey_hist = hist_a
        frames = tracker.track_target(
            detections, 30.0,
            jersey_hist_map={1: hist_a, 7: hist_a, 9: hist_b},
        )
        # After drop, should re-lock onto track 7 (same colour + proximity), not 9
        late = [f for f in frames if f["frame"] >= 20 and f["state"] in ("tracked", "reacquired")]
        self.assertGreaterEqual(len(late), 1)
        self.assertIn(7, tracker.target_track_ids)


if __name__ == "__main__":
    unittest.main()
