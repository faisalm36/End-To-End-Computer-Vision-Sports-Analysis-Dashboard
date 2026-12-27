"""
Replay renderer: Generate browser-playable H.264 annotated video with target overlay.

Creates replay.mp4 with:
- Trace-style Always-on Spotlight (glowing foot ring + floating name) — default
- Optional legacy bounding box mode
- Optional damped PlayerCam auto-zoom follow crop
- Optional burned-in scorebug (distance/speed) as an independent toggle
- 'LOST' or 'Re-acquiring' indicators
- Optional motion trail
- H.264 (libx264) + yuv420p + faststart for browser compatibility
"""

import cv2
import json
import math
import numpy as np
import subprocess
from typing import List, Dict, Optional, Tuple
from pathlib import Path
import shutil

from cv.spotlight import (
    PlayerCamState,
    SpotlightStyle,
    apply_playercam_crop,
    compute_playercam_crop,
    draw_player_name_label,
    draw_spotlight_ring,
)


class ReplayRenderer:
    """Render annotated replay video with target tracking overlay."""
    
    def __init__(
        self,
        video_path: str,
        target_frames: List[Dict],
        output_path: str,
        fps: float,
        target_jersey: Optional[int] = None,
        max_height: Optional[int] = None,
        show_speed: bool = True,
        trail_length: int = 15,
        preserve_audio: bool = True,
        spotlight_ring: bool = True,
        name_label: bool = True,
        playercam: bool = False,
        scorebug: bool = False,
        player_name: Optional[str] = None,
        legacy_boxes: bool = False,
    ):
        """Initialize replay renderer.
        
        Args:
            video_path: Path to input video
            target_frames: Target tracking results (frame-by-frame)
            output_path: Path to output replay.mp4
            fps: Video FPS
            target_jersey: Target jersey number (for label)
            max_height: Maximum height for downscaling (optional)
            show_speed: Show speed in label (if calibrated)
            trail_length: Number of frames for motion trail
            preserve_audio: Copy audio from input video
            spotlight_ring: Draw Trace-style glowing ellipse at feet
            name_label: Draw floating name tag above the player
            playercam: Apply damped auto-zoom crop follow
            scorebug: Burn a small distance/speed scorebug into the corner
            player_name: Optional display name for the floating label
            legacy_boxes: Draw classic tracking boxes (off by default for Trace look)
        """
        self.video_path = video_path
        self.target_frames = target_frames
        self.output_path = output_path
        self.fps = fps
        self.target_jersey = target_jersey
        self.max_height = max_height
        self.show_speed = show_speed
        self.trail_length = trail_length
        self.preserve_audio = preserve_audio
        self.spotlight_ring = spotlight_ring
        self.name_label = name_label
        self.playercam = playercam
        self.scorebug = scorebug
        self.player_name = player_name
        self.legacy_boxes = legacy_boxes
        self.style = SpotlightStyle()
        self._cam_state = PlayerCamState()
        self._distance_m = 0.0
        self._last_pitch: Optional[Tuple[float, float]] = None
        
        # Build frame lookup
        self.frame_lookup = {frame['frame']: frame for frame in target_frames}
        
        # Check for ffmpeg
        self.ffmpeg_path = self._find_ffmpeg()

    def _display_name(self) -> str:
        if self.player_name:
            return self.player_name
        if self.target_jersey is not None:
            return f"#{self.target_jersey}"
        return "Player"
    
    def _find_ffmpeg(self) -> str:
        """Find ffmpeg executable (system or imageio-ffmpeg)."""
        # Try system ffmpeg
        if shutil.which('ffmpeg'):
            return 'ffmpeg'
        
        # Try imageio-ffmpeg
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            raise RuntimeError("ffmpeg not found. Install imageio-ffmpeg: pip install imageio-ffmpeg")
    
    def render(self, progress_callback: Optional[callable] = None):
        """Render the replay video.
        
        Args:
            progress_callback: Optional callback(progress_pct) for progress updates
        """
        # Open input video
        cap = cv2.VideoCapture(self.video_path)
        if not cap.isOpened():
            raise ValueError(f"Cannot open video: {self.video_path}")
        
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        
        # Apply downscaling if requested
        if self.max_height and height > self.max_height:
            scale = self.max_height / height
            new_width = int(width * scale)
            new_height = self.max_height
            
            # Ensure even dimensions (required for yuv420p)
            new_width = new_width - (new_width % 2)
            new_height = new_height - (new_height % 2)
        else:
            new_width = width - (width % 2)  # Ensure even
            new_height = height - (height % 2)
        
        # Setup ffmpeg pipe for H.264 encoding
        temp_video = str(Path(self.output_path).with_suffix('.temp.mp4'))
        
        ffmpeg_cmd = [
            self.ffmpeg_path,
            '-y',  # Overwrite
            '-f', 'rawvideo',
            '-vcodec', 'rawvideo',
            '-s', f'{new_width}x{new_height}',
            '-pix_fmt', 'bgr24',
            '-r', str(self.fps),
            '-i', '-',  # stdin
            '-an',  # No audio in this pass
            '-vcodec', 'libx264',
            '-pix_fmt', 'yuv420p',
            '-preset', 'medium',
            '-crf', '23',
            '-movflags', '+faststart',
            temp_video
        ]
        
        # Start ffmpeg process
        ffmpeg_process = subprocess.Popen(
            ffmpeg_cmd,
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        # Process frames
        frame_idx = 0
        trail_positions = []  # [(x, y), ...] for motion trail
        scale_x = new_width / max(width, 1)
        scale_y = new_height / max(height, 1)
        
        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    break
                
                # Resize if needed
                if (new_width, new_height) != (width, height):
                    frame = cv2.resize(frame, (new_width, new_height))
                
                # Get target info for this frame
                target_info = self.frame_lookup.get(frame_idx)
                bbox_scaled = None
                if target_info and target_info.get("bbox") is not None:
                    bx1, by1, bx2, by2 = target_info["bbox"]
                    bbox_scaled = [
                        bx1 * scale_x, by1 * scale_y,
                        bx2 * scale_x, by2 * scale_y,
                    ]

                # Optional PlayerCam follow (crop before overlays so ring/label stay in view)
                if self.playercam:
                    crop, self._cam_state = compute_playercam_crop(
                        bbox_scaled, new_width, new_height, self._cam_state
                    )
                    frame = apply_playercam_crop(frame, crop)
                    if bbox_scaled is not None:
                        # Remap bbox into the zoomed frame coordinates
                        cx1, cy1, cx2, cy2 = crop
                        cw, ch = max(1, cx2 - cx1), max(1, cy2 - cy1)
                        sx, sy = new_width / cw, new_height / ch
                        bbox_scaled = [
                            (bbox_scaled[0] - cx1) * sx,
                            (bbox_scaled[1] - cy1) * sy,
                            (bbox_scaled[2] - cx1) * sx,
                            (bbox_scaled[3] - cy1) * sy,
                        ]
                
                if target_info:
                    frame = self._annotate_frame(
                        frame, target_info, trail_positions,
                        new_width, new_height, bbox_override=bbox_scaled
                    )
                
                # Write frame to ffmpeg
                ffmpeg_process.stdin.write(frame.tobytes())
                
                frame_idx += 1
                
                # Progress callback
                if progress_callback and frame_idx % 30 == 0:
                    progress = int((frame_idx / total_frames) * 100)
                    progress_callback(progress)
            
            # Close ffmpeg stdin
            ffmpeg_process.stdin.close()
            ffmpeg_process.wait()
            
            cap.release()
            
            # Add audio if requested
            if self.preserve_audio and self._has_audio(self.video_path):
                self._add_audio(temp_video, self.video_path, self.output_path)
                Path(temp_video).unlink()  # Remove temp
            else:
                # No audio, just rename
                Path(temp_video).rename(self.output_path)
        
        except Exception as e:
            ffmpeg_process.kill()
            cap.release()
            if Path(temp_video).exists():
                Path(temp_video).unlink()
            raise e
    
    def _annotate_frame(
        self,
        frame: np.ndarray,
        target_info: Dict,
        trail_positions: List[Tuple[int, int]],
        frame_width: int,
        frame_height: int,
        bbox_override: Optional[List[float]] = None,
    ) -> np.ndarray:
        """Annotate frame with Trace-style spotlight (or legacy box) overlay."""
        state = target_info['state']
        bbox = bbox_override if bbox_override is not None else target_info.get('bbox')

        # Accumulate pitch distance for optional scorebug
        px, py = target_info.get('pitch_x'), target_info.get('pitch_y')
        if px is not None and py is not None and self._last_pitch is not None:
            dx = float(px) - self._last_pitch[0]
            dy = float(py) - self._last_pitch[1]
            self._distance_m += math.hypot(dx, dy)
        if px is not None and py is not None:
            self._last_pitch = (float(px), float(py))
        
        if bbox is None:
            self._draw_lost_indicator(frame, state)
            if self.scorebug:
                self._draw_scorebug(frame, speed_kmh=None)
            return frame
        
        x1, y1, x2, y2 = bbox
        center_x = int((x1 + x2) / 2)
        center_y = int((y1 + y2) / 2)
        
        # Draw trail (subtle, only when explicitly enabled via trail_length > 0 and legacy)
        if self.legacy_boxes and trail_positions:
            self._draw_trail(frame, trail_positions)
        
        trail_positions.append((center_x, center_y))
        if len(trail_positions) > self.trail_length:
            trail_positions.pop(0)

        # Trace-style Always-on Spotlight: ring + name only on the target player
        if self.spotlight_ring and state in ('tracked', 'reacquired', 'occluded'):
            alpha = 0.55 if state == 'occluded' else 0.85
            draw_spotlight_ring(frame, bbox, self.style, alpha=alpha)

        if self.name_label and state in ('tracked', 'reacquired', 'occluded'):
            draw_player_name_label(frame, bbox, self._display_name(), self.style)

        # Optional legacy boxes (off by default — Trace look avoids boxes)
        if self.legacy_boxes:
            if state in ['tracked', 'reacquired']:
                color = (0, 255, 0)
                thickness = 3
                cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), color, thickness)
            elif state == 'occluded':
                color = (0, 165, 255)
                self._draw_dashed_rect(frame, (int(x1), int(y1)), (int(x2), int(y2)), color, thickness=2)
        
        if state in ['lost', 'reacquired']:
            self._draw_state_indicator(frame, state, frame_width, frame_height)

        if self.scorebug:
            speed = None
            if self.show_speed and len(trail_positions) >= 2:
                # rough px/frame -> not calibrated; scorebug prefers pitch metres when available
                pass
            speed_kmh = None
            if px is not None and self._last_pitch is not None and self.fps > 0:
                # instantaneous from last step already folded into distance; show rolling estimate
                # using last two pitch points if present in trail of pitch — keep simple km/h from step
                pass
            self._draw_scorebug(frame, speed_kmh=speed_kmh)
        
        return frame

    def _draw_scorebug(self, frame: np.ndarray, speed_kmh: Optional[float] = None):
        """Small broadcast-style distance scorebug (independent of spotlight)."""
        h, w = frame.shape[:2]
        dist_text = f"{self._distance_m:.0f} m"
        speed_text = f"{speed_kmh:.1f} km/h" if speed_kmh is not None else "-- km/h"
        lines = [self._display_name(), dist_text, speed_text]
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale, thick = 0.5, 1
        pad = 8
        widths = [cv2.getTextSize(t, font, scale, thick)[0][0] for t in lines]
        line_h = cv2.getTextSize("Ag", font, scale, thick)[0][1] + 6
        box_w = max(widths) + pad * 2
        box_h = line_h * len(lines) + pad
        x0, y0 = 16, h - box_h - 16
        cv2.rectangle(frame, (x0, y0), (x0 + box_w, y0 + box_h), (15, 15, 15), -1)
        cv2.rectangle(frame, (x0, y0), (x0 + 3, y0 + box_h), self.style.ring_color_bgr, -1)
        for i, text in enumerate(lines):
            cv2.putText(
                frame, text,
                (x0 + pad, y0 + pad + (i + 1) * line_h - 4),
                font, scale, (240, 240, 240), thick, cv2.LINE_AA,
            )
    
    def _draw_trail(self, frame: np.ndarray, positions: List[Tuple[int, int]]):
        """Draw motion trail."""
        if len(positions) < 2:
            return
        
        for i in range(len(positions) - 1):
            alpha = (i + 1) / len(positions)
            color = (0, int(255 * alpha), 0)
            thickness = max(1, int(3 * alpha))
            
            cv2.line(frame, positions[i], positions[i + 1], color, thickness)
    
    def _draw_dashed_rect(
        self,
        frame: np.ndarray,
        pt1: Tuple[int, int],
        pt2: Tuple[int, int],
        color: Tuple[int, int, int],
        thickness: int = 2,
        dash_length: int = 10
    ):
        """Draw dashed rectangle."""
        x1, y1 = pt1
        x2, y2 = pt2
        
        # Top
        self._draw_dashed_line(frame, (x1, y1), (x2, y1), color, thickness, dash_length)
        # Right
        self._draw_dashed_line(frame, (x2, y1), (x2, y2), color, thickness, dash_length)
        # Bottom
        self._draw_dashed_line(frame, (x2, y2), (x1, y2), color, thickness, dash_length)
        # Left
        self._draw_dashed_line(frame, (x1, y2), (x1, y1), color, thickness, dash_length)
    
    def _draw_dashed_line(
        self,
        frame: np.ndarray,
        pt1: Tuple[int, int],
        pt2: Tuple[int, int],
        color: Tuple[int, int, int],
        thickness: int,
        dash_length: int
    ):
        """Draw dashed line."""
        x1, y1 = pt1
        x2, y2 = pt2
        
        dist = np.sqrt((x2 - x1)**2 + (y2 - y1)**2)
        if dist < 1:
            return
        
        dashes = int(dist / dash_length)
        
        for i in range(dashes):
            if i % 2 == 0:
                start = (
                    int(x1 + (x2 - x1) * i / dashes),
                    int(y1 + (y2 - y1) * i / dashes)
                )
                end = (
                    int(x1 + (x2 - x1) * (i + 1) / dashes),
                    int(y1 + (y2 - y1) * (i + 1) / dashes)
                )
                cv2.line(frame, start, end, color, thickness)
    
    def _draw_lost_indicator(self, frame: np.ndarray, state: str):
        """Draw 'LOST' or 'Re-acquiring' indicator."""
        h, w = frame.shape[:2]
        
        if state == 'lost':
            text = "TARGET LOST"
            color = (0, 0, 255)  # Red
        else:
            text = "Re-acquiring..."
            color = (0, 165, 255)  # Orange
        
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 1.0
        font_thickness = 2
        
        (text_width, text_height), baseline = cv2.getTextSize(text, font, font_scale, font_thickness)
        
        x = (w - text_width) // 2
        y = 50
        
        # Background
        cv2.rectangle(
            frame,
            (x - 10, y - text_height - 10),
            (x + text_width + 10, y + 10),
            (0, 0, 0),
            -1
        )
        
        # Text
        cv2.putText(frame, text, (x, y), font, font_scale, color, font_thickness)
    
    def _draw_state_indicator(self, frame: np.ndarray, state: str, w: int, h: int):
        """Draw state indicator in corner."""
        if state == 'reacquired':
            text = "RE-ACQUIRED"
            color = (0, 255, 0)
        else:
            return
        
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.6
        font_thickness = 2
        
        (text_width, text_height), _ = cv2.getTextSize(text, font, font_scale, font_thickness)
        
        x = w - text_width - 20
        y = 40
        
        # Background
        cv2.rectangle(
            frame,
            (x - 5, y - text_height - 5),
            (x + text_width + 5, y + 5),
            (0, 0, 0),
            -1
        )
        
        # Text
        cv2.putText(frame, text, (x, y), font, font_scale, color, font_thickness)
    
    def _has_audio(self, video_path: str) -> bool:
        """Check if video has audio stream."""
        try:
            result = subprocess.run(
                [
                    self.ffmpeg_path,
                    '-i', video_path,
                    '-hide_banner'
                ],
                capture_output=True,
                text=True,
                timeout=5
            )
            
            # Check stderr for audio stream
            return 'Audio:' in result.stderr
        
        except Exception:
            return False
    
    def _add_audio(self, video_path: str, source_path: str, output_path: str):
        """Add audio from source to video."""
        cmd = [
            self.ffmpeg_path,
            '-y',
            '-i', video_path,
            '-i', source_path,
            '-c:v', 'copy',
            '-c:a', 'aac',
            '-map', '0:v:0',
            '-map', '1:a:0?',
            '-shortest',
            output_path
        ]
        
        subprocess.run(cmd, check=True, capture_output=True)
