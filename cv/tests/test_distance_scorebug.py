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
        
        # Should accumulate ~10 meters
        final_distance = self.accumulator.get_distance(track_id)
        self.assertAlmostEqual(final_distance, 10.0, delta=0.5)
    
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
        self.assertAlmostEqual(distance_after, 10.0, delta=0.5)
    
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
        
        # With smoothing, should still be close to 10 meters
        # Without smoothing, jitter would inflate distance
        self.assertAlmostEqual(final_distance, 10.0, delta=1.0)
    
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
        
        self.assertAlmostEqual(distance_1, 5.0, delta=0.5)
        self.assertAlmostEqual(distance_2, 10.0, delta=0.5)
    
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
        
        # Should be close to 5 m/s
        self.assertIsNotNone(speed)
        self.assertAlmostEqual(speed, 5.0, delta=1.0)
    
    def test_clamp_to_pitch_bounds(self):
        """Test that positions are clamped to pitch bounds."""
        track_id = 1
        
        # Add position outside pitch
        self.accumulator.add_position(track_id, -10.0, -5.0, 0.0)
        
        # Should be clamped (internally), not cause errors
        self.accumulator.add_position(track_id, 0.0, 0.0, 1 / 30.0)
        
        distance = self.accumulator.get_distance(track_id)
        
        # Should have some distance (from clamped position to 0,0)
        self.assertGreater(distance, 0.0)


class TestScorebugRenderer(unittest.TestCase):
    """Test scorebug rendering."""
    
    def test_render_basic(self):
        """Test basic scorebug rendering."""
        renderer = ScorebugRenderer(
            video_width=1920,
            video_height=1080,
            position="bottom-left",
            scale_factor=1.0
        )
        
        # Create dummy frame
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        
        # Render scorebug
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
    
    def test_render_all_positions(self):
        """Test rendering in all positions."""
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        
        for position in ["bottom-left", "bottom-right", "top-left", "top-right"]:
            renderer = ScorebugRenderer(
                video_width=1920,
                video_height=1080,
                position=position,
                scale_factor=1.0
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
        
        renderer_hd = ScorebugRenderer(1920, 1080, scale_factor=1.0)
        renderer_4k = ScorebugRenderer(3840, 2160, scale_factor=2.0)
        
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


if __name__ == '__main__':
    unittest.main()
