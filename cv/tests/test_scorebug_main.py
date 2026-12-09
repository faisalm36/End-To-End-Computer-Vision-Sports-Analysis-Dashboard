"""Integration test for scorebug main() function."""

import unittest
import tempfile
import json
from pathlib import Path
import numpy as np
import cv2


class TestScorebugMain(unittest.TestCase):
    """Test scorebug main() end-to-end."""
    
    def test_scorebug_main_smoke(self):
        """Test that main() runs end-to-end without crashing."""
        import sys
        import subprocess
        
        # Create a simple test video with moving rectangles
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as video_file:
            video_path = video_file.name
        
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as output_file:
            output_path = output_file.name
        
        with tempfile.NamedTemporaryFile(suffix='.json', delete=False) as metadata_file:
            metadata_path = metadata_file.name
        
        try:
            # Create test video (30 frames, 1 second)
            width, height = 640, 480
            fps = 30
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
            writer = cv2.VideoWriter(video_path, fourcc, fps, (width, height))
            
            for i in range(30):
                frame = np.zeros((height, width, 3), dtype=np.uint8)
                # Draw a moving rectangle (simulates a player)
                x = 100 + i * 10
                y = 200
                cv2.rectangle(frame, (x, y), (x + 50, y + 100), (255, 255, 255), -1)
                writer.write(frame)
            
            writer.release()
            
            # Run scorebug main()
            # Use subprocess to avoid import issues with mocked YOLO
            cmd = [
                sys.executable,
                '-m', 'cv.scorebug',
                '--video', video_path,
                '--out', output_path,
                '--metadata-out', metadata_path,
                '--device', 'cpu',
                '--model', 'yolov8n.pt',
                '--position', 'bottom-left'
            ]
            
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=120,
                cwd=str(Path(__file__).parent.parent.parent)
            )
            
            # Should complete without error
            self.assertEqual(result.returncode, 0,
                           f"Scorebug main() failed: {result.stderr[:500]}")
            
            # Output file should exist
            self.assertTrue(Path(output_path).exists(), "Output video not created")
            
            # Output should be H.264 (or at least MP4)
            # Basic check: file should be non-empty
            self.assertGreater(Path(output_path).stat().st_size, 1000,
                             "Output video is too small")
            
            # Metadata should exist
            self.assertTrue(Path(metadata_path).exists(), "Metadata not created")
            
            # Metadata should be valid JSON
            with open(metadata_path) as f:
                metadata = json.load(f)
            
            # Check metadata structure
            self.assertIn('final_distance_m', metadata)
            self.assertIn('max_speed_kmh', metadata)
            self.assertIn('total_frames', metadata)
            self.assertIn('estimated', metadata)
            self.assertIn('target_track_id', metadata)
            self.assertEqual(metadata['total_frames'], 30)
            
            # Distance should be non-negative
            self.assertGreaterEqual(metadata['final_distance_m'], 0.0)
            
            # Note: synthetic video may not have detections (target_track_id may be None)
            # This test verifies the script runs without crashing
            # For real videos with detections, assert target_track_id is not None
            
        finally:
            # Cleanup
            for path in [video_path, output_path, metadata_path]:
                try:
                    Path(path).unlink()
                except:
                    pass


if __name__ == '__main__':
    unittest.main()
