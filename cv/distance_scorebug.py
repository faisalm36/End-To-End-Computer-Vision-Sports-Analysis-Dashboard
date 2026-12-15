"""Distance scorebug: render live distance covered overlays on video frames.

Single-player focus: tracks one target player through ID switches, occlusions.
Distance starts at 0.0 on first frame, accumulates continuously to final total.

Broadcast graphic: bottom single-row match bar (teams / scores / clock / period)
plus a separate floating telemetry card for the target player. Match chrome is
independent of player telemetry. Rendering uses Pillow + bundled Inter TTF.
"""

from __future__ import annotations

import json
import cv2
import numpy as np
from pathlib import Path
from typing import List, Dict, Tuple, Optional, Any
from collections import deque
from scipy.ndimage import uniform_filter1d

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - Pillow is a declared CV dependency
    Image = ImageDraw = ImageFont = None


# Bundled Inter fonts (OFL) live next to this package under cv/assets/fonts.
_FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"

DEFAULT_MATCH_INFO: Dict[str, Any] = {
    "home_short": "HOME",
    "away_short": "AWAY",
    "home_color": "#1d4ed8",
    "away_color": "#dc2626",
    "home_score": 0,
    "away_score": 0,
    "period": "1H",
    "clock_offset_s": 0,
}


def format_match_clock(offset_s: float, video_time_s: float) -> str:
    """Format match clock as MM:SS from kickoff offset + video time."""
    total = int(max(0.0, float(offset_s or 0.0) + float(video_time_s or 0.0)))
    return f"{total // 60:02d}:{total % 60:02d}"


def normalize_match_info(raw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Merge user match-info with sane defaults; clamp short names to 4 chars."""
    info = dict(DEFAULT_MATCH_INFO)
    if not raw:
        return info
    if "home_short" in raw and raw["home_short"] is not None:
        info["home_short"] = str(raw["home_short"]).strip().upper()[:4] or "HOME"
    if "away_short" in raw and raw["away_short"] is not None:
        info["away_short"] = str(raw["away_short"]).strip().upper()[:4] or "AWAY"
    for key in ("home_color", "away_color"):
        if raw.get(key):
            color = str(raw[key]).strip()
            if not color.startswith("#"):
                color = "#" + color
            info[key] = color[:7]
    for key in ("home_score", "away_score"):
        if raw.get(key) is not None:
            try:
                info[key] = max(0, int(raw[key]))
            except (TypeError, ValueError):
                pass
    period = raw.get("period")
    if period is not None:
        p = str(period).strip().upper()
        if p in {"1H", "2H", "ET", "PEN"}:
            info["period"] = p
        elif p in {"1", "1ST", "FIRST"}:
            info["period"] = "1H"
        elif p in {"2", "2ND", "SECOND"}:
            info["period"] = "2H"
        else:
            info["period"] = p[:3] or "1H"
    if raw.get("clock_offset_s") is not None:
        try:
            info["clock_offset_s"] = max(0, int(float(raw["clock_offset_s"])))
        except (TypeError, ValueError):
            pass
    return info


def load_match_info(path: Optional[str | Path]) -> Dict[str, Any]:
    """Load match-info.json if present; otherwise return defaults."""
    if not path:
        return dict(DEFAULT_MATCH_INFO)
    p = Path(path)
    if not p.exists():
        return dict(DEFAULT_MATCH_INFO)
    try:
        with open(p) as f:
            return normalize_match_info(json.load(f))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return dict(DEFAULT_MATCH_INFO)


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) < 6:
        h = (h + "000000")[:6]
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (r, g, b, alpha)


def write_telemetry_json(
    path: str | Path,
    *,
    fps: float,
    width: int,
    height: int,
    target_track_id: Optional[int],
    tracks: Dict[int, List[List[float]]],
    estimated: bool = False,
    min_duration_s: float = 1.0,
) -> Path:
    """Write compact per-track telemetry JSON for the interactive overlay.

    Each track value is a list of
    ``[frame, x1, y1, x2, y2, cumulative_distance_m, speed_kmh]`` rounded to
    1 decimal where useful. Tracks shorter than ``min_duration_s`` are skipped.
    """
    min_frames = max(1, int(round(float(fps) * float(min_duration_s))))
    compact: Dict[str, List[List[float]]] = {}
    for tid, rows in tracks.items():
        if not rows or len(rows) < min_frames:
            continue
        out_rows = []
        for row in rows:
            frame, x1, y1, x2, y2, dist_m, speed_kmh = row
            out_rows.append([
                int(frame),
                round(float(x1), 1),
                round(float(y1), 1),
                round(float(x2), 1),
                round(float(y2), 1),
                round(float(dist_m), 1),
                round(float(speed_kmh), 1) if speed_kmh is not None else None,
            ])
        compact[str(int(tid))] = out_rows

    payload = {
        "fps": round(float(fps), 3),
        "width": int(width),
        "height": int(height),
        "target_track_id": int(target_track_id) if target_track_id is not None else None,
        "estimated": bool(estimated),
        "tracks": compact,
    }
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    return out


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
    """Render modern broadcast scorebug: bottom match bar + telemetry card.

    The match bar (teams, scores, period, clock) is completely separate from
    player telemetry. Everything scales relative to frame width so it stays
    legible at both ~1280 px and ~3456 px.
    """

    def __init__(
        self,
        video_width: int,
        video_height: int,
        position: str = "bottom-left",
        scale_factor: float = 1.0,
        estimated: bool = False,
        match_info: Optional[Dict[str, Any]] = None,
    ):
        self.video_width = video_width
        self.video_height = video_height
        # Kept for API compatibility; the new design always hugs the bottom.
        self.position = position or "bottom-left"
        self.scale_factor = scale_factor
        self.estimated = estimated
        self.match_info = normalize_match_info(match_info)

        # Scale from frame width (reference: 1920 px HD broadcast).
        base_width = 1920.0
        self.s = max(0.55, (video_width / base_width) * float(scale_factor))

        self.bar_h = max(36, int(52 * self.s))
        self.bar_margin = max(8, int(14 * self.s))
        self.chip_gap = max(4, int(8 * self.s))
        self.chip_pad_x = max(8, int(14 * self.s))
        self.chip_radius = max(4, int(6 * self.s))
        self.score_box_w = max(28, int(40 * self.s))
        self.swatch = max(8, int(12 * self.s))

        self._font_team = self._load_font("Inter-SemiBold.ttf", max(14, int(20 * self.s)))
        self._font_score = self._load_font("Inter-Bold.ttf", max(18, int(26 * self.s)))
        self._font_clock = self._load_font("Inter-Bold.ttf", max(18, int(28 * self.s)))
        self._font_period = self._load_font("Inter-Medium.ttf", max(12, int(16 * self.s)))
        self._font_telem_num = self._load_font("Inter-Bold.ttf", max(22, int(34 * self.s)))
        self._font_telem_unit = self._load_font("Inter-Regular.ttf", max(11, int(14 * self.s)))
        self._font_telem_label = self._load_font("Inter-Medium.ttf", max(11, int(13 * self.s)))

        # Legacy fields referenced by older tests / callers
        self.effective_scale = self.s
        self.base_font_scale = 1.2 * self.s
        self.base_thickness = max(2, int(3 * self.s))
        self.base_padding = int(20 * self.s)
        self.base_margin = self.bar_margin

    @staticmethod
    def _load_font(name: str, size: int):
        if ImageFont is None:
            return None
        path = _FONT_DIR / name
        try:
            if path.exists():
                return ImageFont.truetype(str(path), size=size)
        except OSError:
            pass
        try:
            return ImageFont.load_default()
        except Exception:
            return None

    def render(
        self,
        frame: np.ndarray,
        player_label: str,
        distance_m: float,
        speed_ms: Optional[float] = None,
        *,
        match_info: Optional[Dict[str, Any]] = None,
        video_time_s: float = 0.0,
        telemetry_bbox: Optional[Tuple[float, float, float, float]] = None,
        show_telemetry: bool = True,
        show_bar: bool = True,
    ) -> np.ndarray:
        """Render match bar + optional telemetry card onto a BGR frame."""
        if Image is None:
            raise RuntimeError("Pillow is required for ScorebugRenderer")

        info = normalize_match_info(match_info or self.match_info)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        base = Image.fromarray(rgb).convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        if show_bar:
            self._draw_match_bar(draw, info, video_time_s)

        if show_telemetry:
            self._draw_telemetry_card(
                draw,
                player_label=player_label,
                distance_m=distance_m,
                speed_ms=speed_ms,
                bbox=telemetry_bbox,
            )

        composed = Image.alpha_composite(base, overlay).convert("RGB")
        return cv2.cvtColor(np.array(composed), cv2.COLOR_RGB2BGR)

    def _text_size(self, draw: "ImageDraw.ImageDraw", text: str, font) -> Tuple[int, int]:
        if font is None:
            return (len(text) * 8, 12)
        box = draw.textbbox((0, 0), text, font=font)
        return box[2] - box[0], box[3] - box[1]

    def _rounded_rect(
        self,
        draw: "ImageDraw.ImageDraw",
        xy: Tuple[int, int, int, int],
        fill: Tuple[int, int, int, int],
        radius: int,
        outline: Optional[Tuple[int, int, int, int]] = None,
        width: int = 1,
    ) -> None:
        draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)

    def _draw_match_bar(
        self,
        draw: "ImageDraw.ImageDraw",
        info: Dict[str, Any],
        video_time_s: float,
    ) -> None:
        w, h = self.video_width, self.video_height
        margin = self.bar_margin
        bar_h = self.bar_h
        # Elongated single-row bar hugging the bottom with side insets.
        bar_w = w - 2 * margin
        x0 = margin
        y0 = h - margin - bar_h
        x1 = x0 + bar_w
        y1 = y0 + bar_h
        radius = max(6, int(10 * self.s))

        # Soft drop shadow (subtle depth, no neon/glow).
        sh = max(2, int(3 * self.s))
        self._rounded_rect(
            draw,
            (x0, y0 + sh, x1, y1 + sh),
            (0, 0, 0, 70),
            radius,
        )
        # Translucent body so grass reads through.
        self._rounded_rect(draw, (x0, y0, x1, y1), (12, 16, 22, 168), radius)
        # Thin top bevel highlight + soft rim.
        draw.line(
            (x0 + radius, y0 + 1, x1 - radius, y0 + 1),
            fill=(255, 255, 255, 48),
            width=max(1, int(1 * self.s)),
        )
        draw.rounded_rectangle(
            (x0, y0, x1, y1),
            radius=radius,
            outline=(255, 255, 255, 36),
            width=max(1, int(1 * self.s)),
        )

        clock = format_match_clock(info.get("clock_offset_s", 0), video_time_s)
        home_short = info["home_short"]
        away_short = info["away_short"]
        home_score = str(info["home_score"])
        away_score = str(info["away_score"])
        period = info["period"]

        # Layout: [HOME chip][score]  [CLOCK]  [score][AWAY chip]  [period]
        # Clock is centred between the two score boxes.
        cy = y0 + bar_h // 2
        gap = self.chip_gap
        pad = self.chip_pad_x

        # Measure chips
        home_tw, home_th = self._text_size(draw, home_short, self._font_team)
        away_tw, away_th = self._text_size(draw, away_short, self._font_team)
        hs_w, hs_h = self._text_size(draw, home_score, self._font_score)
        as_w, as_h = self._text_size(draw, away_score, self._font_score)
        clock_w, clock_h = self._text_size(draw, clock, self._font_clock)
        period_w, period_h = self._text_size(draw, period, self._font_period)

        team_chip_h = bar_h - max(8, int(12 * self.s))
        score_box_h = team_chip_h
        score_box_w = max(self.score_box_w, hs_w + pad, as_w + pad)
        home_chip_w = self.swatch + pad // 2 + home_tw + pad
        away_chip_w = self.swatch + pad // 2 + away_tw + pad
        clock_chip_w = clock_w + pad * 2
        clock_chip_h = team_chip_h
        period_chip_w = period_w + pad

        # Center cluster: home_chip | home_score | clock | away_score | away_chip
        cluster_w = (
            home_chip_w + gap + score_box_w + gap + clock_chip_w + gap
            + score_box_w + gap + away_chip_w
        )
        cx = x0 + (bar_w - cluster_w) // 2
        chip_y = y0 + (bar_h - team_chip_h) // 2

        def chip_bg(xy, fill=(255, 255, 255, 22)):
            self._rounded_rect(draw, xy, fill, self.chip_radius)

        # Home team chip
        hx0 = cx
        chip_bg((hx0, chip_y, hx0 + home_chip_w, chip_y + team_chip_h))
        sw = self.swatch
        sw_x = hx0 + pad // 2
        sw_y = chip_y + (team_chip_h - sw) // 2
        draw.rounded_rectangle(
            (sw_x, sw_y, sw_x + sw, sw_y + sw),
            radius=max(2, sw // 4),
            fill=_hex_to_rgba(info["home_color"], 255),
        )
        draw.text(
            (sw_x + sw + pad // 2, cy - home_th // 2 - 1),
            home_short,
            font=self._font_team,
            fill=(245, 247, 250, 255),
        )

        # Home score box (own chip — never run together with away)
        sx0 = hx0 + home_chip_w + gap
        chip_bg((sx0, chip_y, sx0 + score_box_w, chip_y + score_box_h), fill=(0, 0, 0, 90))
        draw.text(
            (sx0 + (score_box_w - hs_w) // 2, cy - hs_h // 2 - 1),
            home_score,
            font=self._font_score,
            fill=(255, 255, 255, 255),
        )

        # Match clock — prominent, centred between score boxes
        clk_x0 = sx0 + score_box_w + gap
        chip_bg(
            (clk_x0, chip_y, clk_x0 + clock_chip_w, chip_y + clock_chip_h),
            fill=(255, 255, 255, 32),
        )
        draw.text(
            (clk_x0 + (clock_chip_w - clock_w) // 2, cy - clock_h // 2 - 1),
            clock,
            font=self._font_clock,
            fill=(255, 255, 255, 255),
        )

        # Away score box
        asx0 = clk_x0 + clock_chip_w + gap
        chip_bg((asx0, chip_y, asx0 + score_box_w, chip_y + score_box_h), fill=(0, 0, 0, 90))
        draw.text(
            (asx0 + (score_box_w - as_w) // 2, cy - as_h // 2 - 1),
            away_score,
            font=self._font_score,
            fill=(255, 255, 255, 255),
        )

        # Away team chip
        ax0 = asx0 + score_box_w + gap
        chip_bg((ax0, chip_y, ax0 + away_chip_w, chip_y + team_chip_h))
        asw_x = ax0 + pad // 2
        draw.rounded_rectangle(
            (asw_x, sw_y, asw_x + sw, sw_y + sw),
            radius=max(2, sw // 4),
            fill=_hex_to_rgba(info["away_color"], 255),
        )
        draw.text(
            (asw_x + sw + pad // 2, cy - away_th // 2 - 1),
            away_short,
            font=self._font_team,
            fill=(245, 247, 250, 255),
        )

        # Period chip (1H/2H) on the right of the bar
        px1 = x1 - pad
        px0 = px1 - period_chip_w
        py0 = chip_y
        if px0 > ax0 + away_chip_w + gap:
            chip_bg((px0, py0, px1, py0 + team_chip_h), fill=(255, 255, 255, 18))
            draw.text(
                (px0 + (period_chip_w - period_w) // 2, cy - period_h // 2 - 1),
                period,
                font=self._font_period,
                fill=(210, 214, 220, 255),
            )

    def _draw_telemetry_card(
        self,
        draw: "ImageDraw.ImageDraw",
        *,
        player_label: str,
        distance_m: float,
        speed_ms: Optional[float],
        bbox: Optional[Tuple[float, float, float, float]],
    ) -> None:
        # Large sans-serif numbers, minimal labels. Separate from match bar.
        if distance_m < 1000.0:
            dist_num = f"{distance_m:.1f}"
            dist_unit = "m"
        else:
            dist_num = f"{distance_m / 1000.0:.2f}"
            dist_unit = "km"
        if self.estimated:
            dist_unit = f"{dist_unit} est."

        if speed_ms is not None:
            speed_num = f"{speed_ms * 3.6:.1f}"
        else:
            speed_num = "--"
        speed_unit = "km/h"

        label = player_label or "Player"
        pad_x = max(10, int(16 * self.s))
        pad_y = max(8, int(12 * self.s))
        gap = max(6, int(10 * self.s))

        dn_w, dn_h = self._text_size(draw, dist_num, self._font_telem_num)
        du_w, du_h = self._text_size(draw, dist_unit, self._font_telem_unit)
        sn_w, sn_h = self._text_size(draw, speed_num, self._font_telem_num)
        su_w, su_h = self._text_size(draw, speed_unit, self._font_telem_unit)
        lb_w, lb_h = self._text_size(draw, label, self._font_telem_label)

        col1_w = max(dn_w + 4 + du_w, sn_w + 4 + su_w)
        card_w = max(col1_w, lb_w) + pad_x * 2
        row_h = max(dn_h, sn_h) + 2
        card_h = pad_y + lb_h + gap // 2 + row_h + gap // 3 + row_h + pad_y

        # Anchor near player bbox (above head); fall back to upper-left inset.
        if bbox is not None:
            x1, y1, x2, y2 = bbox
            cx = (float(x1) + float(x2)) / 2.0
            card_x = int(cx - card_w / 2)
            card_y = int(float(y1) - card_h - max(8, int(12 * self.s)))
        else:
            card_x = self.bar_margin
            card_y = self.bar_margin

        # Clamp inside frame (above the match bar).
        max_y = self.video_height - self.bar_margin - self.bar_h - card_h - 4
        card_x = max(4, min(card_x, self.video_width - card_w - 4))
        card_y = max(4, min(card_y, max(4, max_y)))

        radius = max(8, int(14 * self.s))
        self._rounded_rect(
            draw,
            (card_x, card_y, card_x + card_w, card_y + card_h),
            (10, 14, 20, 175),
            radius,
            outline=(255, 255, 255, 40),
            width=max(1, int(1 * self.s)),
        )
        # Thin top highlight
        draw.line(
            (card_x + radius, card_y + 1, card_x + card_w - radius, card_y + 1),
            fill=(255, 255, 255, 50),
            width=max(1, int(1 * self.s)),
        )

        tx = card_x + pad_x
        ty = card_y + pad_y
        draw.text((tx, ty), label, font=self._font_telem_label, fill=(190, 196, 205, 255))
        ty += lb_h + gap // 2

        draw.text((tx, ty), dist_num, font=self._font_telem_num, fill=(255, 255, 255, 255))
        draw.text(
            (tx + dn_w + 4, ty + dn_h - du_h - 2),
            dist_unit,
            font=self._font_telem_unit,
            fill=(180, 186, 196, 255),
        )
        ty += row_h + gap // 3
        draw.text((tx, ty), speed_num, font=self._font_telem_num, fill=(255, 255, 255, 255))
        draw.text(
            (tx + sn_w + 4, ty + sn_h - su_h - 2),
            speed_unit,
            font=self._font_telem_unit,
            fill=(180, 186, 196, 255),
        )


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
