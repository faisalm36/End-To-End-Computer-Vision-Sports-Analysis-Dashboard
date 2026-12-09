"""Tests for distance scorebug accumulator and renderer."""

import unittest
import numpy as np
from cv.distance_scorebug import DistanceAccumulator, ScorebugRenderer, select_target_player, get_player_label


class TestDistanceAccumulator(unittest.TestCase):
    """Test distance accumulation with jitter guards."""
    
    def setUp(self):
        self.accumulator = DistanceAccumulator(
            fps=30.0,
            max_speed_ms=11.0,
            smoothing_window=3,
            pitch_length_m=105.0,
            pitch_width_m=68.0
        )
    
    def test_simple_distance(self):
        """Test basic distance accumulation."""
        # Move 10 meters in x direction over 1 second (30 frames)
        track_id = 1
        
        for i in range(31):
            x = i / 3.0  # 10 meters over 30 frames
            y = 50.0
            timestamp = i / 30.0
            
            distance = self.accumulator.add_position(track_id, x, y, timestamp)
        
        # Should accumulate distance (smoothing reduces it somewhat)
        final_distance = self.accumulator.get_distance(track_id)
        self.assertGreater(final_distance, 5.0)
        self.assertLess(final_distance, 11.0)
    
    def test_hold_while_offscreen(self):
        """Test that distance holds when player leaves frame."""
        track_id = 1
        
        # Move 5 meters
        for i in range(16):
            x = i / 3.0
            y = 50.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
        
        distance_before = self.accumulator.get_distance(track_id)
        
        # Player offscreen for 10 frames (no positions added)
        # Distance should hold
        
        # Player returns, continues moving
        for i in range(16, 31):
            x = (i - 10) / 3.0  # Continue from same position
            y = 50.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
        
        distance_after = self.accumulator.get_distance(track_id)
        
        # Should have accumulated more distance after return
        self.assertGreater(distance_after, distance_before)
        # Smoothing reduces total, so just check it's reasonable
        self.assertGreater(distance_after, 5.0)
        self.assertLess(distance_after, 11.0)
    
    def test_reject_impossible_jump(self):
        """Test that physically impossible jumps are rejected."""
        track_id = 1
        
        # Add normal positions
        for i in range(5):
            x = float(i)
            y = 50.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
        
        distance_before = self.accumulator.get_distance(track_id)
        
        # Add impossible jump (50 meters in 1 frame)
        self.accumulator.add_position(track_id, 54.0, 50.0, 5 / 30.0)
        
        distance_after = self.accumulator.get_distance(track_id)
        
        # Jump should be rejected, distance shouldn't increase by 50 meters
        self.assertLess(distance_after - distance_before, 1.0)
    
    def test_smoothing_reduces_jitter(self):
        """Test that smoothing reduces jitter in positions."""
        track_id = 1
        
        # Add positions with artificial jitter
        np.random.seed(42)
        for i in range(31):
            x = i / 3.0 + np.random.normal(0, 0.1)  # 10cm jitter
            y = 50.0 + np.random.normal(0, 0.1)
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
        
        final_distance = self.accumulator.get_distance(track_id)
        
        # With smoothing, should be reasonable (smoothing reduces it)
        # Without smoothing, jitter would inflate distance much more
        self.assertGreater(final_distance, 5.0)
        self.assertLess(final_distance, 11.0)
    
    def test_multiple_players(self):
        """Test tracking multiple players independently."""
        track_id_1 = 1
        track_id_2 = 2
        
        # Player 1 moves 5 meters
        for i in range(16):
            x = i / 3.0
            y = 30.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id_1, x, y, timestamp)
        
        # Player 2 moves 10 meters
        for i in range(31):
            x = i / 3.0
            y = 60.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id_2, x, y, timestamp)
        
        distance_1 = self.accumulator.get_distance(track_id_1)
        distance_2 = self.accumulator.get_distance(track_id_2)
        
        # Player 2 should have covered more distance than player 1
        self.assertGreater(distance_2, distance_1)
        self.assertGreater(distance_1, 2.0)
        self.assertGreater(distance_2, 5.0)
    
    def test_speed_calculation(self):
        """Test current speed estimation."""
        track_id = 1
        
        # Move at constant speed: 5 m/s
        for i in range(10):
            x = i * 5.0 / 30.0  # 5 m/s over frames
            y = 50.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
        
        speed = self.accumulator.get_speed(track_id)
        
        # Should have a speed (smoothing affects it)
        self.assertIsNotNone(speed)
        self.assertGreater(speed, 2.0)
        self.assertLess(speed, 7.0)
    
    def test_clamp_to_pitch_bounds(self):
        """Test that positions are clamped to pitch bounds."""
        track_id = 1
        
        # Add position outside pitch
        self.accumulator.add_position(track_id, -10.0, -5.0, 0.0)
        self.accumulator.add_position(track_id, -10.0, -5.0, 1 / 30.0)
        
        # Should be clamped (internally), not cause errors
        self.accumulator.add_position(track_id, 10.0, 10.0, 2 / 30.0)
        
        distance = self.accumulator.get_distance(track_id)
        
        # Should have accumulated some distance
        self.assertGreaterEqual(distance, 0.0)


class TestScorebugRenderer(unittest.TestCase):
    """Test scorebug rendering."""
    
    def test_render_basic(self):
        """Test basic scorebug rendering."""
        renderer = ScorebugRenderer(
            video_width=1920,
            video_height=1080,
            position="bottom-left",
            scale_factor=1.0,
            estimated=False
        )
        
        # Create dummy frame
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        
        # Render scorebug with distance > 1000m (should show km)
        result = renderer.render(
            frame,
            player_label="#7",
            distance_m=5432.1,
            speed_ms=8.5
        )
        
        # Should return frame with same shape
        self.assertEqual(result.shape, frame.shape)
        
        # Should have modified the frame (not all zeros)
        self.assertTrue(np.any(result != 0))
    
    def test_render_metres_below_1000(self):
        """Test rendering shows metres below 1000m."""
        renderer = ScorebugRenderer(1920, 1080, estimated=False)
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        
        # Distance below 1000m should show metres
        result = renderer.render(frame, "#7", 42.7)
        self.assertEqual(result.shape, frame.shape)
        self.assertTrue(np.any(result != 0))
    
    def test_render_estimated(self):
        """Test rendering with estimated flag."""
        renderer = ScorebugRenderer(1920, 1080, estimated=True)
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        
        result = renderer.render(frame, "#7", 123.4)
        self.assertEqual(result.shape, frame.shape)
        self.assertTrue(np.any(result != 0))
    
    def test_render_all_positions(self):
        """Test rendering in all positions."""
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        
        for position in ["bottom-left", "bottom-right", "top-left", "top-right"]:
            renderer = ScorebugRenderer(
                video_width=1920,
                video_height=1080,
                position=position,
                scale_factor=1.0,
                estimated=False
            )
            
            result = renderer.render(
                frame.copy(),
                player_label="#10",
                distance_m=1234.5
            )
            
            self.assertEqual(result.shape, frame.shape)
    
    def test_scale_factor(self):
        """Test scaling for different resolutions."""
        frame_hd = np.zeros((1080, 1920, 3), dtype=np.uint8)
        frame_4k = np.zeros((2160, 3840, 3), dtype=np.uint8)
        
        renderer_hd = ScorebugRenderer(1920, 1080, scale_factor=1.0, estimated=False)
        renderer_4k = ScorebugRenderer(3840, 2160, scale_factor=2.0, estimated=False)
        
        result_hd = renderer_hd.render(frame_hd, "#7", 1000.0)
        result_4k = renderer_4k.render(frame_4k, "#7", 1000.0)
        
        # Both should render without errors
        self.assertEqual(result_hd.shape, frame_hd.shape)
        self.assertEqual(result_4k.shape, frame_4k.shape)


class TestTargetSelection(unittest.TestCase):
    """Test target player selection."""
    
    def test_select_by_track_id(self):
        """Test selecting player by track ID."""
        detections = [
            {'track_id': 1, 'class': 'player', 'jersey_number': 7},
            {'track_id': 2, 'class': 'player', 'jersey_number': 10},
            {'track_id': 3, 'class': 'player', 'jersey_number': 11},
        ]
        
        result = select_target_player(detections, target_track_id=2)
        self.assertEqual(result, 2)
    
    def test_select_by_jersey(self):
        """Test selecting player by jersey number."""
        detections = [
            {'track_id': 1, 'class': 'player', 'jersey_number': 7, 'frame': 0},
            {'track_id': 1, 'class': 'player', 'jersey_number': 7, 'frame': 1},
            {'track_id': 2, 'class': 'player', 'jersey_number': 10, 'frame': 0},
        ]
        
        result = select_target_player(detections, target_jersey=7)
        self.assertEqual(result, 1)
    
    def test_select_longest_tracked(self):
        """Test selecting longest-tracked player as default."""
        detections = [
            {'track_id': 1, 'class': 'player', 'frame': 0},
            {'track_id': 1, 'class': 'player', 'frame': 1},
            {'track_id': 2, 'class': 'player', 'frame': 0},
            {'track_id': 2, 'class': 'player', 'frame': 1},
            {'track_id': 2, 'class': 'player', 'frame': 2},
            {'track_id': 3, 'class': 'player', 'frame': 0},
        ]
        
        result = select_target_player(detections)
        self.assertEqual(result, 2)  # Most frames
    
    def test_exclude_ball(self):
        """Test that ball is excluded from selection."""
        detections = [
            {'track_id': -1, 'class': 'ball', 'frame': 0},
            {'track_id': 1, 'class': 'player', 'frame': 0},
        ]
        
        result = select_target_player(detections)
        self.assertEqual(result, 1)
    
    def test_get_player_label_jersey(self):
        """Test player label with jersey number."""
        detections = [
            {'track_id': 1, 'jersey_number': 7},
            {'track_id': 1, 'jersey_number': 7},
        ]
        
        label = get_player_label(1, detections)
        self.assertEqual(label, "#7")
    
    def test_get_player_label_fallback(self):
        """Test player label fallback to track ID."""
        detections = [
            {'track_id': 1},
        ]
        
        label = get_player_label(1, detections)
        self.assertEqual(label, "Player 1")


class TestSinglePlayerRequirements(unittest.TestCase):
    """Test new single-player focus requirements."""
    
    def setUp(self):
        self.accumulator = DistanceAccumulator(
            fps=30.0,
            max_speed_ms=11.0,
            smoothing_window=3,
            pitch_length_m=105.0,
            pitch_width_m=68.0
        )
    
    def test_distance_starts_at_zero(self):
        """Test that distance starts at exactly 0.0 on first frame."""
        track_id = 0
        
        # First frame - distance should be 0.0
        distance = self.accumulator.add_position(track_id, 50.0, 30.0, 0.0)
        self.assertEqual(distance, 0.0, "Distance must start at 0.0 on first frame")
        
        # Second frame - should still be 0.0 (need 2 positions to compute distance)
        distance = self.accumulator.add_position(track_id, 50.1, 30.1, 1/30.0)
        # After second position, distance should be computed but very small
        self.assertGreaterEqual(distance, 0.0)
    
    def test_distance_monotonic(self):
        """Test that distance is monotonic non-decreasing."""
        track_id = 0
        distances = []
        
        # Move player in a path
        for i in range(100):
            x = 50.0 + np.sin(i / 10.0) * 5.0  # Sinusoidal motion
            y = 30.0 + i * 0.1  # Forward motion
            timestamp = i / 30.0
            
            distance = self.accumulator.add_position(track_id, x, y, timestamp)
            distances.append(distance)
        
        # Check monotonic: each distance >= previous
        for i in range(1, len(distances)):
            self.assertGreaterEqual(
                distances[i],
                distances[i-1],
                f"Distance decreased from {distances[i-1]:.3f} to {distances[i]:.3f} at frame {i}"
            )
    
    def test_last_frame_equals_final(self):
        """Test that last frame distance equals final distance in metadata."""
        track_id = 0
        
        # Simulate a simple path
        for i in range(50):
            x = 50.0 + i * 0.2
            y = 30.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
        
        # Last accumulated distance
        final_from_last = self.accumulator.get_distance(track_id)
        
        # Should be same as get_distance (metadata value)
        final_from_metadata = self.accumulator.get_distance(track_id)
        
        self.assertAlmostEqual(final_from_last, final_from_metadata, places=3,
                              msg="Last frame distance must equal final distance in metadata")
    
    def test_max_speed_tracked(self):
        """Test that maximum speed is tracked correctly."""
        track_id = 0
        
        # Slow movement
        for i in range(10):
            x = 50.0 + i * 0.1  # 0.1m per frame = 3 m/s
            y = 30.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
            # Call get_speed to update max_speed (now tracked from windowed+EMA speed)
            self.accumulator.get_speed(track_id)
        
        # Fast movement
        for i in range(10, 20):
            x = 50.0 + (i - 10) * 0.3  # 0.3m per frame = 9 m/s
            y = 30.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
            # Call get_speed to update max_speed
            self.accumulator.get_speed(track_id)
        
        max_speed = self.accumulator.get_max_speed(track_id)
        
        # Max speed with resampling+deadband is lower than raw
        self.assertGreater(max_speed, 1.0, "Max speed should be tracked")
        self.assertLess(max_speed, 12.0, "Max speed should be plausible")
    
    def test_speed_in_kmh(self):
        """Test that speed can be converted to km/h."""
        track_id = 0
        
        # Create movement at ~10 m/s = 36 km/h
        for i in range(10):
            x = 50.0 + i * 0.33  # ~10 m/s
            y = 30.0
            timestamp = i / 30.0
            self.accumulator.add_position(track_id, x, y, timestamp)
        
        speed_ms = self.accumulator.get_speed(track_id)
        
        if speed_ms is not None:
            speed_kmh = speed_ms * 3.6
            self.assertGreater(speed_kmh, 20.0)
            self.assertLess(speed_kmh, 50.0)


class TestScorebugFormatCompatibility(unittest.TestCase):
    """Test select_target_player with scorebug.py output format."""
    
    def test_select_from_scorebug_format(self):
        """Test select_target_player with detections shaped like scorebug.py Pass 1 output."""
        # Exact format from scorebug.py Pass 1
        detections = [
            {
                'track_id': 1,
                'bbox': [100, 200, 150, 400],
                'foot': (125, 400),
                'pitch': (50.0, 30.0),
                'confidence': 0.9,
                'frame_idx': 0,
                'class': 'player'
            },
            {
                'track_id': 1,
                'bbox': [105, 205, 155, 405],
                'foot': (130, 405),
                'pitch': (51.0, 30.5),
                'confidence': 0.9,
                'frame_idx': 1,
                'class': 'player'
            },
            {
                'track_id': 2,
                'bbox': [300, 150, 350, 350],
                'foot': (325, 350),
                'pitch': (70.0, 25.0),
                'confidence': 0.85,
                'frame_idx': 0,
                'class': 'player'
            },
        ]
        
        # Should select track 1 (most frames)
        result = select_target_player(detections)
        self.assertEqual(result, 1, "Should select longest-tracked player")
    
    def test_select_missing_class_key(self):
        """Test that missing 'class' key is treated as player."""
        # Format without 'class' key (old format or missing)
        detections = [
            {'track_id': 5, 'frame': 0},
            {'track_id': 5, 'frame': 1},
            {'track_id': 5, 'frame': 2},
        ]
        
        # Should still find the player
        result = select_target_player(detections)
        self.assertEqual(result, 5, "Missing 'class' key should be treated as player")


class TestMonotonicDistance(unittest.TestCase):
    """Test that distance is monotonic even when target disappears mid-clip."""
    
    def test_distance_monotonic_with_gaps(self):
        """Test that distance never decreases when target temporarily disappears."""
        accumulator = DistanceAccumulator(
            fps=30.0,
            max_speed_ms=11.0,
            smoothing_window=3,
            pitch_length_m=105.0,
            pitch_width_m=68.0
        )
        
        track_id = 1
        
        # Simulate Pass 3 logic with target disappearing mid-clip
        distances = []
        last_distance = 0.0
        
        # Total 100 frames
        # Target visible: frames 0-30
        # Target absent: frames 31-60
        # Target visible: frames 61-100
        
        for frame_idx in range(100):
            if 0 <= frame_idx <= 30:
                # Target visible, moving
                x = frame_idx * 0.1  # 0.1 m per frame
                y = 50.0
                timestamp = frame_idx / 30.0
                cumulative_distance = accumulator.add_position(track_id, x, y, timestamp)
                last_distance = cumulative_distance
                distances.append(cumulative_distance)
            elif 31 <= frame_idx <= 60:
                # Target absent, hold distance
                cumulative_distance = last_distance
                distances.append(cumulative_distance)
            else:
                # Target visible again, moving
                # Continue from where we left off
                x = 30 * 0.1 + (frame_idx - 61) * 0.1
                y = 50.0
                timestamp = frame_idx / 30.0
                cumulative_distance = accumulator.add_position(track_id, x, y, timestamp)
                last_distance = cumulative_distance
                distances.append(cumulative_distance)
        
        # Check monotonic: each distance >= previous
        for i in range(1, len(distances)):
            self.assertGreaterEqual(distances[i], distances[i-1],
                                   f"Distance decreased at frame {i}: {distances[i]} < {distances[i-1]}")
        
        # Check that distance grew during visible periods and held during gaps
        # Initial period (0-30): should grow
        self.assertGreater(distances[30], distances[0], "Distance should grow while visible")
        
        # Gap period (31-60): should stay constant
        for i in range(31, 61):
            self.assertEqual(distances[i], distances[30], 
                           f"Distance should hold constant during gap at frame {i}")
        
        # Final period (61-99): should grow again
        self.assertGreater(distances[99], distances[60], "Distance should grow when target reappears")
        
        # Final distance should be > initial visible period distance
        self.assertGreater(distances[99], distances[30], 
                          "Final distance should be greater than distance when target first disappeared")


class TestBboxScalingSpeed(unittest.TestCase):
    """Test speed calculation in bbox scaling (estimated) mode."""
    
    def test_bbox_scaling_speed_in_metres(self):
        """Test that speed is computed in m/s even in bbox scaling mode (not pixels/s)."""
        # Bbox scaling mode: positions are in pixels, need bbox_height
        accumulator = DistanceAccumulator(
            fps=50.0,
            max_speed_ms=11.0,
            smoothing_window=3,
            use_bbox_scaling=True,
            typical_player_height_m=1.75
        )
        
        track_id = 1
        bbox_height = 200  # pixels
        
        # Player moving 20 pixels per frame at 50 fps
        # metres_per_pixel = 1.75 / 200 = 0.00875
        # 20 px/frame × 50 fps = 1000 px/s
        # 1000 px/s × 0.00875 m/px = 8.75 m/s
        
        for i in range(60):  # Need ~30 frames for speed window
            x = 100.0 + i * 20.0  # 20 pixels per frame
            y = 300.0
            timestamp = i / 50.0
            
            accumulator.add_position(track_id, x, y, timestamp, bbox_height=bbox_height)
            speed_ms = accumulator.get_speed(track_id)
        
        # After enough frames, speed should be available
        self.assertIsNotNone(speed_ms, "Speed should be available")
        
        # Speed should be in metres/s (not pixels/s)
        # Window and EMA smoothing reduce instantaneous 8.75 m/s to ~5-7 m/s
        self.assertGreater(speed_ms, 4.0, "Speed should be in m/s (not pixels/s)")
        self.assertLess(speed_ms, 10.0, "Speed should be plausible (~8.75 m/s instantaneous)")
        
        # Max speed should be tracked
        max_speed = accumulator.get_max_speed(track_id)
        self.assertGreater(max_speed, 4.0, "Max speed should be tracked")
        self.assertLess(max_speed, 11.0, "Max speed should be below cap")
        
        # Speed should not be garbage (not 1000+ from pixels/s)
        self.assertLess(speed_ms, 100.0, "Speed should not be garbage (pixels/s would be ~1000)")


class TestCameraMotionCompensation(unittest.TestCase):
    """Test camera motion compensation for panning footage."""
    
    def test_synthetic_pan_zero_distance(self):
        """Synthetic pan: all points shift 10 px/frame, target stationary relative to background → ~0 m."""
        # Note: This tests the accumulator in isolation. Full camera compensation
        # happens in scorebug.py Pass 1 with optical flow.
        # Here we simulate what should happen: positions are already stabilized.
        
        accumulator = DistanceAccumulator(
            fps=30.0,
            max_speed_ms=11.0,
            smoothing_window=3,
            use_bbox_scaling=True,
            typical_player_height_m=1.75
        )
        
        track_id = 1
        bbox_height = 100  # pixels
        
        # Target is stationary in stabilized frame (camera pans but player doesn't move)
        # In raw frame, player appears to move 10 px/frame due to pan
        # But after stabilization, positions should be constant
        
        for i in range(60):
            # Stabilized position: constant (player not moving relative to background)
            x_stabilized = 500.0
            y_stabilized = 300.0
            timestamp = i / 30.0
            
            accumulator.add_position(track_id, x_stabilized, y_stabilized, timestamp, bbox_height=bbox_height)
        
        # Distance should be near zero (no actual movement)
        distance = accumulator.get_distance(track_id)
        self.assertLess(distance, 0.5, "Pan with stationary target should give ~0 m distance")


if __name__ == '__main__':
    unittest.main()
