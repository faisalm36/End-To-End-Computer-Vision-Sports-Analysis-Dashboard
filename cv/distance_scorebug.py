"""Distance scorebug: render live distance covered overlays on video frames.

Single-player focus: tracks one target player through ID switches, occlusions.
Distance starts at 0.0 on first frame, accumulates continuously to final total.
"""

import cv2
import numpy as np
from typing import List, Dict, Tuple, Optional
from collections import deque
from scipy.ndimage import uniform_filter1d


class DistanceAccumulator:
    """Accumulate distance per tracked player with jitter guards and smoothing."""
    
    def __init__(
        self,
        fps: float = 30.0,
        max_speed_ms: float = 11.0,  # ~40 km/h, physically plausible for sprints
        smoothing_window: int = 3,
        pitch_length_m: float = 105.0,
        pitch_width_m: float = 68.0,
        use_bbox_scaling: bool = False,
        typical_player_height_m: float = 1.75,
        speed_window_seconds: float = 0.5,
        speed_ema_alpha: float = 0.3
    ):
        """Initialize distance accumulator.
        
        Args:
            fps: Video frames per second
            max_speed_ms: Maximum plausible speed in m/s (reject jumps above this)
            smoothing_window: Number of frames to smooth positions (reduce jitter)
            pitch_length_m: Pitch length in meters
            pitch_width_m: Pitch width in meters
            speed_window_seconds: Time window for speed calculation (seconds)
            speed_ema_alpha: EMA alpha for speed smoothing (0-1, higher = more responsive)
        """
        self.fps = fps
        self.max_speed_ms = max_speed_ms
        self.smoothing_window = smoothing_window
        self.pitch_length_m = pitch_length_m
        self.pitch_width_m = pitch_width_m
        self.use_bbox_scaling = use_bbox_scaling
        self.typical_player_height_m = typical_player_height_m
        self.speed_window_seconds = speed_window_seconds
        self.speed_ema_alpha = speed_ema_alpha
        
        # Per-player state: track_id -> {positions, distances, cumulative_distance, last_valid_pos}
        self.player_state: Dict[int, Dict] = {}
    
    def add_position(
        self,
        track_id: int,
        pitch_x: float,
        pitch_y: float,
        timestamp: float,
        bbox_height: Optional[float] = None
    ) -> float:
        """Add position for a player and return cumulative distance.
        
        Args:
            track_id: Player track ID
            pitch_x: Pitch x coordinate in meters (foot position) OR pixel x if use_bbox_scaling
            pitch_y: Pitch y coordinate in meters (foot position) OR pixel y if use_bbox_scaling
            timestamp: Timestamp in seconds
            bbox_height: Height of player bbox in pixels (required if use_bbox_scaling)
        
        Returns:
            Cumulative distance in meters
        """
        # Initialize state for new track
        if track_id not in self.player_state:
            # Keep longer history for windowed speed calculation
            speed_window_frames = max(int(self.speed_window_seconds * self.fps), 10)
            self.player_state[track_id] = {
                'positions': deque(maxlen=self.smoothing_window),
                'timestamps': deque(maxlen=self.smoothing_window),
                'bbox_heights': deque() if self.use_bbox_scaling else None,  # Store ALL for stable median
                'cumulative_distance': 0.0,
                'last_valid_pos': None,
                'last_valid_time': None,
                'max_speed': 0.0,
                # For speed calculation (mode-independent: use cumulative distance in metres)
                'speed_history_distances': deque(maxlen=speed_window_frames),
                'speed_history_timestamps': deque(maxlen=speed_window_frames),
                'ema_speed': None,
                # For trajectory resampling (0.2s intervals)
                'resample_positions': [],
                'resample_timestamps': [],
                'last_resample_time': None
            }
        
        state = self.player_state[track_id]
        
        # For bbox scaling mode, store bbox height
        if self.use_bbox_scaling and bbox_height is not None:
            state['bbox_heights'].append(bbox_height)
        
        # Clamp to bounds (pitch bounds for calibrated, or no clamping for pixel coords)
        if not self.use_bbox_scaling:
            pitch_x = np.clip(pitch_x, -5.0, self.pitch_length_m + 5.0)
            pitch_y = np.clip(pitch_y, -5.0, self.pitch_width_m + 5.0)
        
        # Add to position buffer
        state['positions'].append((pitch_x, pitch_y))
        state['timestamps'].append(timestamp)
        
        # Need at least 2 positions to compute distance
        if len(state['positions']) < 2:
            state['last_valid_pos'] = (pitch_x, pitch_y)
            state['last_valid_time'] = timestamp
            return state['cumulative_distance']
        
        # Smooth positions to reduce jitter
        positions_array = np.array(state['positions'])
        if len(positions_array) >= self.smoothing_window:
            smoothed = uniform_filter1d(positions_array, size=self.smoothing_window, axis=0, mode='nearest')
            curr_smooth = smoothed[-1]
        else:
            # Not enough for full smoothing, use raw
            curr_smooth = positions_array[-1]
        
        # Trajectory resampling: accumulate distance from resampled positions (~0.2s intervals)
        resample_interval = 0.2  # seconds
        deadband_m = 0.05  # metres, ignore tiny steps
        
        if state['last_resample_time'] is None or (timestamp - state['last_resample_time']) >= resample_interval:
            # Resample position at this interval
            state['resample_positions'].append(curr_smooth)
            state['resample_timestamps'].append(timestamp)
            state['last_resample_time'] = timestamp
            
            # Compute distance from last resampled position
            if len(state['resample_positions']) >= 2:
                prev_resample = state['resample_positions'][-2]
                dx = curr_smooth[0] - prev_resample[0]
                dy = curr_smooth[1] - prev_resample[1]
                distance_pixels = np.sqrt(dx**2 + dy**2)
                
                # Convert to meters with stable full-track median scale
                if self.use_bbox_scaling:
                    if state['bbox_heights'] and len(state['bbox_heights']) > 0:
                        # Use median of ALL bbox heights (stable scale)
                        median_height = np.median(list(state['bbox_heights']))
                        meters_per_pixel = self.typical_player_height_m / max(median_height, 10.0)
                        distance_m = distance_pixels * meters_per_pixel
                    else:
                        return state['cumulative_distance']
                else:
                    distance_m = distance_pixels
                
                # Apply deadband: ignore tiny steps (jitter)
                if distance_m >= deadband_m:
                    # Time delta
                    dt = state['resample_timestamps'][-1] - state['resample_timestamps'][-2]
                    
                    # Reject physically impossible jumps
                    if dt > 0:
                        speed_ms = distance_m / dt
                        if speed_ms <= self.max_speed_ms:
                            state['cumulative_distance'] += distance_m
        
        # Update last valid position
        state['last_valid_pos'] = curr_smooth
        state['last_valid_time'] = timestamp
        
        # Add to speed history (mode-independent: cumulative distance in metres + timestamp)
        state['speed_history_distances'].append(state['cumulative_distance'])
        state['speed_history_timestamps'].append(timestamp)
        
        return state['cumulative_distance']
    
    def get_distance(self, track_id: int) -> float:
        """Get cumulative distance for a player.
        
        Args:
            track_id: Player track ID
        
        Returns:
            Cumulative distance in meters
        """
        if track_id not in self.player_state:
            return 0.0
        return self.player_state[track_id]['cumulative_distance']
    
    def get_max_speed(self, track_id: int) -> float:
        """Get maximum speed recorded for a player.
        
        Args:
            track_id: Player track ID
        
        Returns:
            Maximum speed in m/s
        """
        if track_id not in self.player_state:
            return 0.0
        return self.player_state[track_id].get('max_speed', 0.0)
    
    def get_speed(self, track_id: int) -> Optional[float]:
        """Get current speed estimate for a player using windowed calculation with EMA smoothing.
        
        Mode-independent: uses cumulative distance in metres (not positions).
        
        Args:
            track_id: Player track ID
        
        Returns:
            Current speed in m/s, or None if not available
        """
        if track_id not in self.player_state:
            return None
        
        state = self.player_state[track_id]
        
        # Need enough history for windowed calculation
        speed_distances = state['speed_history_distances']
        speed_timestamps = state['speed_history_timestamps']
        
        if len(speed_distances) < 2:
            return None
        
        # Compute speed over the window (cumulative distance delta / time delta)
        distance_delta_m = speed_distances[-1] - speed_distances[0]
        dt = speed_timestamps[-1] - speed_timestamps[0]
        
        if dt <= 0:
            return state.get('ema_speed')
        
        # Compute instantaneous speed over window
        window_speed_ms = distance_delta_m / dt
        
        # Cap at max_speed_ms (don't return garbage in estimated mode)
        if window_speed_ms > self.max_speed_ms:
            window_speed_ms = self.max_speed_ms
        
        # Apply EMA smoothing
        if state['ema_speed'] is None:
            state['ema_speed'] = window_speed_ms
        else:
            state['ema_speed'] = (self.speed_ema_alpha * window_speed_ms + 
                                  (1 - self.speed_ema_alpha) * state['ema_speed'])
        
        # Cap EMA at max_speed_ms
        state['ema_speed'] = min(state['ema_speed'], self.max_speed_ms)
        
        # Update max speed from EMA (plausible max, not spikes)
        state['max_speed'] = max(state['max_speed'], state['ema_speed'])
        
        return state['ema_speed']


class ScorebugRenderer:
    """Render distance scorebug on video frames."""
    
    def __init__(
        self,
        video_width: int,
        video_height: int,
        position: str = "bottom-left",
        scale_factor: float = 1.0,
        estimated: bool = False
    ):
        """Initialize scorebug renderer.
        
        Args:
            video_width: Video width in pixels
            video_height: Video height in pixels
            position: Position of scorebug ("bottom-left", "bottom-right", "top-left", "top-right")
            scale_factor: Scale factor for scorebug size (1.0 = default, 2.0 = 2x larger for 4K)
            estimated: Whether distances are estimated (no calibration)
        """
        self.video_width = video_width
        self.video_height = video_height
        self.position = position
        self.scale_factor = scale_factor
        self.estimated = estimated
        
        # Scorebug should be 22-25% of frame width for readability on broadcast footage
        target_scorebug_width_ratio = 0.23  # 23% of frame width
        base_width = 1920  # Reference width where scale_factor=1.0 gives good results
        
        # Scale relative to frame width to maintain proportion
        width_scale = video_width / base_width
        self.effective_scale = scale_factor * width_scale
        
        # Font scale for large readable text (bold)
        self.base_font_scale = 1.2 * self.effective_scale
        self.base_thickness = max(2, int(3 * self.effective_scale))
        self.base_padding = int(20 * self.effective_scale)
        self.base_margin = int(30 * self.effective_scale)
        
    def render(
        self,
        frame: np.ndarray,
        player_label: str,
        distance_m: float,
        speed_ms: Optional[float] = None
    ) -> np.ndarray:
        """Render scorebug on frame.
        
        Args:
            frame: Video frame (BGR)
            player_label: Player label (name, number, or ID)
            distance_m: Distance covered in meters
            speed_ms: Optional current speed in m/s
        
        Returns:
            Frame with scorebug rendered
        """
        # Build text lines
        # Show metres below 1000m (1 decimal), km above (2 decimals)
        if distance_m < 1000.0:
            distance_text = f"Distance {distance_m:.1f} m"
        else:
            distance_text = f"Distance {distance_m / 1000.0:.2f} km"
        
        # Mark as estimated if no calibration
        if self.estimated:
            distance_text += " (est.)"
        
        lines = [
            player_label,
            distance_text
        ]
        # Always show speed line (or '-- km/h' if not available)
        if speed_ms is not None:
            speed_kmh = speed_ms * 3.6
            lines.append(f"{speed_kmh:.1f} km/h")
        else:
            lines.append("-- km/h")
        
        # Measure text
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = self.base_font_scale
        thickness = self.base_thickness
        
        line_heights = []
        line_widths = []
        for line in lines:
            (w, h), baseline = cv2.getTextSize(line, font, font_scale, thickness)
            line_heights.append(h + baseline)
            line_widths.append(w)
        
        max_width = max(line_widths)
        total_height = sum(line_heights) + (len(lines) - 1) * self.base_padding // 2
        
        # Box dimensions
        box_width = max_width + 2 * self.base_padding
        box_height = total_height + 2 * self.base_padding
        
        # Position
        if self.position == "bottom-left":
            x = self.base_margin
            y = self.video_height - self.base_margin - box_height
        elif self.position == "bottom-right":
            x = self.video_width - self.base_margin - box_width
            y = self.video_height - self.base_margin - box_height
        elif self.position == "top-left":
            x = self.base_margin
            y = self.base_margin
        else:  # top-right
            x = self.video_width - self.base_margin - box_width
            y = self.base_margin
        
        # Clamp to frame bounds
        x = max(0, min(x, self.video_width - box_width))
        y = max(0, min(y, self.video_height - box_height))
        
        # Draw semi-transparent rounded box
        overlay = frame.copy()
        
        # Rounded rectangle (approximate with cv2.rectangle + corner circles)
        corner_radius = int(8 * self.scale_factor)
        
        # Main rectangle
        cv2.rectangle(
            overlay,
            (x + corner_radius, y),
            (x + box_width - corner_radius, y + box_height),
            (0, 0, 0),
            -1
        )
        cv2.rectangle(
            overlay,
            (x, y + corner_radius),
            (x + box_width, y + box_height - corner_radius),
            (0, 0, 0),
            -1
        )
        
        # Corner circles
        cv2.circle(overlay, (x + corner_radius, y + corner_radius), corner_radius, (0, 0, 0), -1)
        cv2.circle(overlay, (x + box_width - corner_radius, y + corner_radius), corner_radius, (0, 0, 0), -1)
        cv2.circle(overlay, (x + corner_radius, y + box_height - corner_radius), corner_radius, (0, 0, 0), -1)
        cv2.circle(overlay, (x + box_width - corner_radius, y + box_height - corner_radius), corner_radius, (0, 0, 0), -1)
        
        # Blend with transparency
        alpha = 0.75
        frame = cv2.addWeighted(overlay, alpha, frame, 1 - alpha, 0)
        
        # Draw text lines
        text_y = y + self.base_padding + line_heights[0]
        for i, line in enumerate(lines):
            # Center text in box
            text_x = x + self.base_padding
            
            # First line (player label) in bold white
            if i == 0:
                color = (255, 255, 255)
                line_thickness = thickness + 1
            else:
                color = (200, 200, 200)
                line_thickness = thickness
            
            cv2.putText(
                frame,
                line,
                (text_x, text_y),
                font,
                font_scale,
                color,
                line_thickness,
                cv2.LINE_AA
            )
            
            if i < len(lines) - 1:
                text_y += line_heights[i] + self.base_padding // 2
        
        return frame


def select_target_player(
    detections: List[Dict],
    target_track_id: Optional[int] = None,
    target_jersey: Optional[int] = None,
    homography = None
) -> Optional[int]:
    """Select target player from detections.
    
    Args:
        detections: List of detection dicts with track_id, jersey_number, etc.
        target_track_id: Optional track ID to select
        target_jersey: Optional jersey number to select
        homography: Optional homography transform (to validate pitch coords)
    
    Returns:
        Selected track_id, or None if no suitable target
    """
    # Filter player detections (exclude ball, treat missing class as player)
    player_detections = [d for d in detections 
                        if d.get('class', 'player') == 'player' 
                        and d.get('track_id', -1) > 0]
    
    if not player_detections:
        return None
    
    # If track_id specified, use it
    if target_track_id is not None:
        if any(d['track_id'] == target_track_id for d in player_detections):
            return target_track_id
        return None
    
    # If jersey specified, find matching player
    if target_jersey is not None:
        candidates = [d for d in player_detections if d.get('jersey_number') == target_jersey]
        if candidates:
            # Return most frequent track_id with this jersey
            track_ids = [d['track_id'] for d in candidates]
            return max(set(track_ids), key=track_ids.count)
        return None
    
    # Default: select longest-tracked player (most frames)
    # Filter out non-players: referees/linesmen are typically outliers in size or color
    
    # Compute median bbox size for each track
    track_data = {}
    for d in player_detections:
        tid = d['track_id']
        if tid not in track_data:
            track_data[tid] = {'count': 0, 'sizes': []}
        track_data[tid]['count'] += 1
        bbox = d.get('bbox')
        if bbox:
            height = bbox[3] - bbox[1]
            track_data[tid]['sizes'].append(height)
    
    # Compute median bbox height for each track
    for tid, data in track_data.items():
        if data['sizes']:
            data['median_height'] = np.median(data['sizes'])
        else:
            data['median_height'] = 0
    
    # Find typical player size range (exclude outliers like referees)
    all_medians = [data['median_height'] for data in track_data.values() if data['median_height'] > 0]
    if all_medians:
        global_median = np.median(all_medians)
        # Referees/linesmen are often 1.3-1.5x typical player size (or much smaller if distant)
        # Keep tracks within 0.6x to 1.4x of global median
        min_size = global_median * 0.6
        max_size = global_median * 1.4
        
        # Filter tracks in typical size range
        typical_tracks = {tid: data for tid, data in track_data.items()
                         if min_size <= data['median_height'] <= max_size}
        
        if typical_tracks:
            # Return longest-tracked player in typical size range
            return max(typical_tracks, key=lambda tid: typical_tracks[tid]['count'])
    
    # Fallback: longest-tracked overall
    return max(track_data, key=lambda tid: track_data[tid]['count'])


def get_player_label(
    track_id: int,
    detections: List[Dict]
) -> str:
    """Get player label for scorebug.
    
    Args:
        track_id: Player track ID
        detections: List of detection dicts
    
    Returns:
        Player label string (jersey number, name, or ID)
    """
    # Find detections for this player
    player_detections = [d for d in detections if d.get('track_id') == track_id]
    
    if not player_detections:
        return f"Player #{track_id}"
    
    # Try jersey number
    jerseys = [d.get('jersey_number') for d in player_detections if d.get('jersey_number') is not None]
    if jerseys:
        jersey = max(set(jerseys), key=jerseys.count)
        return f"#{jersey}"
    
    # Fallback to track ID
    return f"Player {track_id}"
