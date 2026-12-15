"""Integration test for scorebug main() function."""

import unittest
import tempfile
import json
from pathlib import Path
import subprocess
import sys
import cv2
import numpy as np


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
            
            # Max speed should be plausible (under 32 km/h for normal play)
            self.assertLess(metadata['max_speed_kmh'], 32,
                           "Max speed should be plausible (< 32 km/h)")
            
            # Verify scorebug is drawn on ALL frames (even when target absent)
            cap = cv2.VideoCapture(output_path)
            cap_source = cv2.VideoCapture(str(test_video))
            
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            self.assertEqual(frame_count, metadata['total_frames'],
                           "Output frame count should match metadata")
            
            # Sample frames to check scorebug presence
            # Check first frame (before target likely appears)
            # Check middle frame (target likely visible)
            # Check last frame (target may be absent)
            test_frames = [0, frame_count // 2, frame_count - 1]
            
            scorebug_present_count = 0
            for frame_idx in test_frames:
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ret, frame = cap.read()
                self.assertTrue(ret, f"Could not read frame {frame_idx}")
                
                cap_source.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ret_src, frame_src = cap_source.read()
                self.assertTrue(ret_src, f"Could not read source frame {frame_idx}")
                
                # Scorebug is in bottom-left, check that region differs from source
                # Bottom-left 300x150 region
                h, w = frame.shape[:2]
                scorebug_region = frame[h-150:h, 0:300]
                source_region = frame_src[h-150:h, 0:300]
                
                # Compute difference
                diff = cv2.absdiff(scorebug_region, source_region)
                mean_diff = np.mean(diff)
                
                # Scorebug should cause visible difference (mean diff > 10)
                if mean_diff > 10:
                    scorebug_present_count += 1
            
            # Scorebug should be present on all sampled frames
            self.assertEqual(scorebug_present_count, len(test_frames),
                           f"Scorebug should be present on all frames, found on {scorebug_present_count}/{len(test_frames)}")
            
            cap.release()
            cap_source.release()
        
        finally:
            # Cleanup
            for path in [output_path, metadata_path]:
                try:
                    Path(path).unlink()
                except:
                    pass
    
    def test_scorebug_max_speed_nonzero(self):
        """Test that main() produces max_speed > 0 (not broken by mode-independent speed calc)."""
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
            # (May use default calibration or estimated, doesn't matter)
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
            
            # Metadata should exist
            self.assertTrue(Path(metadata_path).exists(), "Metadata not created")
            
            # Metadata should be valid JSON
            with open(metadata_path) as f:
                metadata = json.load(f)
            
            # Should have detections
            self.assertIsNotNone(metadata.get('target_track_id'), "Should have target")
            
            # Max speed should be > 0 (not broken by mode-independent speed calc)
            self.assertGreater(metadata['max_speed_kmh'], 0.0,
                             "Max speed should be > 0 (not broken in bbox scaling mode)")
            self.assertLess(metadata['max_speed_kmh'], 32.0,
                           "Max speed should be plausible (< 32 km/h)")
        
        finally:
            # Cleanup
            for path in [output_path, metadata_path]:
                try:
                    Path(path).unlink()
                except:
                    pass


if __name__ == '__main__':
    unittest.main()
