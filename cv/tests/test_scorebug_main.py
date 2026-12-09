"""Integration test for scorebug main() function."""

import unittest
import tempfile
import json
from pathlib import Path
import subprocess
import sys


class TestScorebugMain(unittest.TestCase):
    """Test scorebug main() end-to-end with real video."""
    
    def test_scorebug_main_real_video(self):
        """Test that main() runs end-to-end with real people detected."""
        # Try to download OpenCV test video with people
        test_video = Path('/tmp/vtest_10s.mp4')
        
        # Download if not exists
        if not test_video.exists():
            try:
                import urllib.request
                urllib.request.urlretrieve(
                    'https://github.com/opencv/opencv/raw/4.x/samples/data/vtest.avi',
                    '/tmp/vtest.avi'
                )
                # Trim to 10 seconds
                subprocess.run([
                    'ffmpeg', '-y', '-i', '/tmp/vtest.avi', '-t', '10',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(test_video)
                ], capture_output=True, timeout=30)
            except Exception as e:
                self.skipTest(f"Could not download test video: {e}")
        
        if not test_video.exists():
            self.skipTest("Test video not available")
        
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as output_file:
            output_path = output_file.name
        
        with tempfile.NamedTemporaryFile(suffix='.json', delete=False) as metadata_file:
            metadata_path = metadata_file.name
        
        try:
            # Run scorebug main()
            cmd = [
                sys.executable,
                '-m', 'cv.scorebug',
                '--video', str(test_video),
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
                timeout=180,
                cwd=str(Path(__file__).parent.parent.parent)
            )
            
            # Should complete without error
            self.assertEqual(result.returncode, 0,
                           f"Scorebug main() failed: {result.stderr[:500]}")
            
            # Output file should exist
            self.assertTrue(Path(output_path).exists(), "Output video not created")
            
            # Output should be non-empty
            self.assertGreater(Path(output_path).stat().st_size, 10000,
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
            self.assertIn('frames_tracked', metadata)
            
            # With real people, should have detections
            self.assertIsNotNone(metadata['target_track_id'], 
                                "Real video should have detected target")
            self.assertGreater(metadata['frames_tracked'], 0,
                             "Should have tracked frames")
            self.assertGreater(metadata['final_distance_m'], 0,
                             "Should have non-zero distance")
            
            # Distance should be plausible (not inflated)
            # 10 second clip, max ~100m
            self.assertLess(metadata['final_distance_m'], 150,
                           "Distance should be plausible for 10s clip")
        
        finally:
            # Cleanup
            for path in [output_path, metadata_path]:
                try:
                    Path(path).unlink()
                except:
                    pass


if __name__ == '__main__':
    unittest.main()
