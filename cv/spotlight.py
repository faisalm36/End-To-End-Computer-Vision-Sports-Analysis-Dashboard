"""
Trace-style PlayerFocus / Always-on Spotlight helpers.

Pure geometry + appearance utilities (no heavy CV deps beyond OpenCV/numpy) used by:
- TargetTracker re-acquisition (jersey color histogram + proximity)
- SpotlightRenderer (glowing foot ring, floating name label, damped PlayerCam crop)
- Highlight clip suggestions from single-player telemetry
"""

from __future__ import annotations

import math
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import cv2
import numpy as np


# --------------------------------------------------------------------------- jersey color histogram
def extract_jersey_histogram(
    frame_bgr: np.ndarray,
    bbox: Sequence[float],
    bins: int = 16,
) -> Optional[np.ndarray]:
    """HSV hue+sat histogram of the upper-torso crop (jersey region). Returns L1-normalised vector or None."""
    if frame_bgr is None or frame_bgr.size == 0:
        return None
    h, w = frame_bgr.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in bbox]
    x1, y1 = max(0, int(x1)), max(0, int(y1))
    x2, y2 = min(w, int(x2)), min(h, int(y2))
    if x2 - x1 < 4 or y2 - y1 < 8:
        return None
    # Upper 55% of the box ≈ torso / jersey
    torso_y2 = y1 + max(4, int((y2 - y1) * 0.55))
    crop = frame_bgr[y1:torso_y2, x1:x2]
    if crop.size == 0:
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [bins, bins], [0, 180, 0, 256])
    hist = hist.flatten().astype(np.float64)
    s = hist.sum()
    if s <= 0:
        return None
    return hist / s


def compare_jersey_histograms(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> float:
    """Bhattacharyya-style similarity in [0, 1] (1 = identical)."""
    if a is None or b is None or a.shape != b.shape:
        return 0.0
    # Correlation coefficient mapped to [0, 1]
    a0, b0 = a - a.mean(), b - b.mean()
    denom = (np.linalg.norm(a0) * np.linalg.norm(b0))
    if denom < 1e-12:
        return 0.0
    corr = float(np.dot(a0, b0) / denom)
    return max(0.0, min(1.0, (corr + 1.0) / 2.0))


def proximity_score(
    bbox: Sequence[float],
    last_bbox: Optional[Sequence[float]],
    max_jump_factor: float = 2.5,
) -> float:
    """1 when centres coincide, 0 when farther than max_jump_factor * last box height."""
    if last_bbox is None:
        return 1.0
    lx1, ly1, lx2, ly2 = [float(v) for v in last_bbox]
    x1, y1, x2, y2 = [float(v) for v in bbox]
    lh = max(ly2 - ly1, 1.0)
    cx = (x1 + x2) / 2 - (lx1 + lx2) / 2
    cy = (y1 + y2) / 2 - (ly1 + ly2) / 2
    dist = math.hypot(cx, cy)
    limit = lh * max_jump_factor
    if dist >= limit:
        return 0.0
    return 1.0 - dist / limit


def reacquisition_score(
    bbox: Sequence[float],
    last_bbox: Optional[Sequence[float]],
    candidate_hist: Optional[np.ndarray],
    target_hist: Optional[np.ndarray],
    color_weight: float = 0.55,
) -> float:
    """Combined proximity + jersey-colour score for lightweight re-lock after a brief drop."""
    prox = proximity_score(bbox, last_bbox)
    color = compare_jersey_histograms(candidate_hist, target_hist) if target_hist is not None else prox
    w = max(0.0, min(1.0, color_weight))
    return (1.0 - w) * prox + w * color


# --------------------------------------------------------------------------- PlayerCam auto-zoom
@dataclass
class PlayerCamState:
    """EMA-smoothed crop window for Trace-style PlayerCam follow."""
    cx: float = 0.0
    cy: float = 0.0
    zoom: float = 1.0
    initialized: bool = False


def compute_playercam_crop(
    bbox: Optional[Sequence[float]],
    frame_w: int,
    frame_h: int,
    state: Optional[PlayerCamState] = None,
    *,
    target_zoom: float = 2.2,
    padding: float = 1.8,
    damping: float = 0.18,
    lost_zoom_decay: float = 0.04,
) -> Tuple[Tuple[int, int, int, int], PlayerCamState]:
    """Return (x1, y1, x2, y2) crop (even dims) + updated state.

    Damped follow keeps the player framed without jitter. When bbox is None (lost),
    the crop slowly widens toward full frame.
    """
    state = state or PlayerCamState()
    fw, fh = max(2, int(frame_w)), max(2, int(frame_h))

    if bbox is not None:
        x1, y1, x2, y2 = [float(v) for v in bbox]
        bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
        tcx, tcy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        # Zoom so the padded player fills a comfortable share of the frame
        needed_w = bw * padding
        needed_h = bh * padding
        z_w = fw / needed_w
        z_h = fh / needed_h
        desired_zoom = max(1.0, min(target_zoom, min(z_w, z_h)))
    else:
        tcx = state.cx if state.initialized else fw / 2.0
        tcy = state.cy if state.initialized else fh / 2.0
        desired_zoom = max(1.0, state.zoom - lost_zoom_decay) if state.initialized else 1.0

    if not state.initialized:
        state.cx, state.cy, state.zoom = tcx, tcy, desired_zoom
        state.initialized = True
    else:
        a = max(0.01, min(1.0, damping))
        state.cx += (tcx - state.cx) * a
        state.cy += (tcy - state.cy) * a
        state.zoom += (desired_zoom - state.zoom) * a

    crop_w = fw / max(state.zoom, 1.0)
    crop_h = fh / max(state.zoom, 1.0)
    # Keep even dimensions for yuv420p
    crop_w = max(2, int(round(crop_w)) - int(round(crop_w)) % 2)
    crop_h = max(2, int(round(crop_h)) - int(round(crop_h)) % 2)

    x1 = int(round(state.cx - crop_w / 2))
    y1 = int(round(state.cy - crop_h / 2))
    x1 = max(0, min(x1, fw - crop_w))
    y1 = max(0, min(y1, fh - crop_h))
    x2 = x1 + crop_w
    y2 = y1 + crop_h
    return (x1, y1, x2, y2), state


def apply_playercam_crop(frame: np.ndarray, crop: Tuple[int, int, int, int]) -> np.ndarray:
    """Crop then resize back to original frame size (letterbox-free stretch)."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = crop
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 - x1 < 2 or y2 - y1 < 2:
        return frame
    cropped = frame[y1:y2, x1:x2]
    return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_LINEAR)


# --------------------------------------------------------------------------- Spotlight ring + name label
@dataclass
class SpotlightStyle:
    ring_color_bgr: Tuple[int, int, int] = (80, 220, 255)  # warm gold-ish in BGR-ish cyan-gold Trace feel
    ring_glow_color_bgr: Tuple[int, int, int] = (40, 140, 220)
    label_bg_bgr: Tuple[int, int, int] = (20, 20, 20)
    label_fg_bgr: Tuple[int, int, int] = (255, 255, 255)
    ring_thickness: int = 2
    glow_layers: int = 3


def foot_ellipse_from_bbox(bbox: Sequence[float]) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """Centre + (axis_x, axis_y) for a Trace-style ellipse at the player's feet."""
    x1, y1, x2, y2 = [float(v) for v in bbox]
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    cx = int(round((x1 + x2) / 2.0))
    cy = int(round(y2 - bh * 0.04))  # slightly above the bottom edge
    ax = max(8, int(round(bw * 0.55)))
    ay = max(4, int(round(bw * 0.22)))
    return (cx, cy), (ax, ay)


def draw_spotlight_ring(
    frame: np.ndarray,
    bbox: Sequence[float],
    style: Optional[SpotlightStyle] = None,
    alpha: float = 0.85,
) -> np.ndarray:
    """Draw a soft glowing ellipse at the player's feet (only the target — no boxes)."""
    style = style or SpotlightStyle()
    center, axes = foot_ellipse_from_bbox(bbox)
    overlay = frame.copy()
    for i in range(style.glow_layers, 0, -1):
        scale = 1.0 + 0.18 * i
        thickness = style.ring_thickness + i
        color = style.ring_glow_color_bgr if i > 1 else style.ring_color_bgr
        cv2.ellipse(
            overlay,
            center,
            (int(axes[0] * scale), int(axes[1] * scale)),
            0,
            0,
            360,
            color,
            thickness,
            lineType=cv2.LINE_AA,
        )
    cv2.ellipse(
        overlay,
        center,
        axes,
        0,
        0,
        360,
        style.ring_color_bgr,
        style.ring_thickness + 1,
        lineType=cv2.LINE_AA,
    )
    a = max(0.0, min(1.0, alpha))
    cv2.addWeighted(overlay, a, frame, 1.0 - a, 0, frame)
    return frame


def draw_player_name_label(
    frame: np.ndarray,
    bbox: Sequence[float],
    name: str,
    style: Optional[SpotlightStyle] = None,
) -> np.ndarray:
    """Clean floating name tag above the player's head."""
    style = style or SpotlightStyle()
    name = (name or "Player").strip() or "Player"
    x1, y1, x2, y2 = [float(v) for v in bbox]
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.55
    thickness = 1
    (tw, th), baseline = cv2.getTextSize(name, font, font_scale, thickness)
    pad_x, pad_y = 8, 5
    box_w, box_h = tw + pad_x * 2, th + pad_y * 2 + baseline
    cx = int(round((x1 + x2) / 2.0))
    label_x = int(round(cx - box_w / 2))
    label_y = int(round(y1 - box_h - 8))
    h, w = frame.shape[:2]
    label_x = max(2, min(label_x, w - box_w - 2))
    if label_y < 2:
        label_y = int(round(y2 + 8))
    label_y = max(2, min(label_y, h - box_h - 2))

    # Soft rounded-ish rect via filled rectangle + thin accent underline
    cv2.rectangle(
        frame,
        (label_x, label_y),
        (label_x + box_w, label_y + box_h),
        style.label_bg_bgr,
        -1,
        lineType=cv2.LINE_AA,
    )
    cv2.rectangle(
        frame,
        (label_x, label_y + box_h - 2),
        (label_x + box_w, label_y + box_h),
        style.ring_color_bgr,
        -1,
        lineType=cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        name,
        (label_x + pad_x, label_y + pad_y + th),
        font,
        font_scale,
        style.label_fg_bgr,
        thickness,
        lineType=cv2.LINE_AA,
    )
    return frame


# --------------------------------------------------------------------------- Highlight suggestions + clip trim
@dataclass
class HighlightSuggestion:
    start_t: float
    end_t: float
    kind: str  # sprint | high_speed | motion_burst
    score: float
    label: str = ""

    def to_dict(self) -> Dict:
        return {
            "start_t": round(self.start_t, 3),
            "end_t": round(self.end_t, 3),
            "kind": self.kind,
            "score": round(self.score, 3),
            "label": self.label or self.kind.replace("_", " ").title(),
        }


def _frame_speeds(frames: Sequence[Dict], fps: float) -> List[Optional[float]]:
    """Pixel-space centre speeds (px/s) between consecutive tracked frames."""
    speeds: List[Optional[float]] = [None] * len(frames)
    prev_i = None
    for i, f in enumerate(frames):
        bbox = f.get("bbox")
        if not bbox or f.get("state") in ("lost", None) and f.get("status") == "lost":
            continue
        if bbox is None:
            continue
        if prev_i is None:
            prev_i = i
            continue
        pb = frames[prev_i].get("bbox")
        if not pb:
            prev_i = i
            continue
        dt = max(1e-3, (i - prev_i) / max(fps, 1e-3))
        cx = (bbox[0] + bbox[2]) / 2 - (pb[0] + pb[2]) / 2
        cy = (bbox[1] + bbox[3]) / 2 - (pb[1] + pb[3]) / 2
        # Support both xyxy and xywh-ish if third value < second: treat as xyxy when x2>x1
        if len(bbox) == 4 and bbox[2] > bbox[0] and bbox[3] > bbox[1]:
            cx = (bbox[0] + bbox[2]) / 2 - (pb[0] + pb[2]) / 2
            cy = (bbox[1] + bbox[3]) / 2 - (pb[1] + pb[3]) / 2
        else:
            # normalised [x,y,w,h] — still fine for relative speed ranking
            cx = (bbox[0] + bbox[2] / 2) - (pb[0] + pb[2] / 2)
            cy = (bbox[1] + bbox[3] / 2) - (pb[1] + pb[3] / 2)
        speeds[i] = math.hypot(cx, cy) / dt
        prev_i = i
    return speeds


def suggest_highlights(
    frames: Sequence[Dict],
    fps: float,
    *,
    min_duration_s: float = 1.5,
    max_duration_s: float = 6.0,
    pad_s: float = 0.6,
    top_k: int = 5,
    sprint_percentile: float = 90.0,
) -> List[HighlightSuggestion]:
    """Auto-detect sprint / high-speed moments from single-player track telemetry."""
    if not frames or fps <= 0:
        return []
    speeds = _frame_speeds(frames, fps)
    valid = [s for s in speeds if s is not None]
    if len(valid) < 5:
        return []
    threshold = float(np.percentile(valid, sprint_percentile))
    if threshold <= 0:
        return []

    # Build contiguous high-speed runs
    runs: List[Tuple[int, int, float]] = []
    start = None
    peak = 0.0
    for i, s in enumerate(speeds):
        hot = s is not None and s >= threshold
        if hot:
            if start is None:
                start = i
                peak = s
            else:
                peak = max(peak, s)
        elif start is not None:
            runs.append((start, i - 1, peak))
            start = None
            peak = 0.0
    if start is not None:
        runs.append((start, len(speeds) - 1, peak))

    suggestions: List[HighlightSuggestion] = []
    duration = len(frames) / fps
    for a, b, peak in runs:
        t0 = max(0.0, a / fps - pad_s)
        t1 = min(duration, (b + 1) / fps + pad_s)
        if t1 - t0 < min_duration_s:
            mid = (t0 + t1) / 2
            t0 = max(0.0, mid - min_duration_s / 2)
            t1 = min(duration, t0 + min_duration_s)
        if t1 - t0 > max_duration_s:
            t1 = t0 + max_duration_s
        kind = "sprint" if peak >= threshold * 1.15 else "high_speed"
        suggestions.append(
            HighlightSuggestion(
                start_t=t0,
                end_t=t1,
                kind=kind,
                score=peak / max(threshold, 1e-6),
                label="Sprint burst" if kind == "sprint" else "High-speed moment",
            )
        )

    suggestions.sort(key=lambda s: s.score, reverse=True)
    # Non-overlapping top_k
    picked: List[HighlightSuggestion] = []
    for s in suggestions:
        if any(not (s.end_t <= p.start_t or s.start_t >= p.end_t) for p in picked):
            continue
        picked.append(s)
        if len(picked) >= top_k:
            break
    picked.sort(key=lambda s: s.start_t)
    return picked


def _find_ffmpeg() -> str:
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise RuntimeError("ffmpeg not found") from exc


def trim_highlight_clip(
    video_path: str,
    output_path: str,
    start_t: float,
    end_t: float,
    *,
    reencode: bool = True,
) -> str:
    """Cut [start_t, end_t] to a browser-playable H.264 MP4 (yuv420p + faststart)."""
    if end_t <= start_t:
        raise ValueError("end_t must be greater than start_t")
    duration = end_t - start_t
    ffmpeg = _find_ffmpeg()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if reencode:
        cmd = [
            ffmpeg, "-y",
            "-ss", f"{start_t:.3f}",
            "-i", str(video_path),
            "-t", f"{duration:.3f}",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-preset", "veryfast",
            "-crf", "23",
            "-movflags", "+faststart",
            "-an",
            str(out),
        ]
    else:
        cmd = [
            ffmpeg, "-y",
            "-ss", f"{start_t:.3f}",
            "-i", str(video_path),
            "-t", f"{duration:.3f}",
            "-c", "copy",
            "-movflags", "+faststart",
            str(out),
        ]
    result = subprocess.run(cmd, capture_output=True, timeout=300)
    if result.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        err = (result.stderr or b"").decode("utf-8", errors="replace")[-500:]
        raise RuntimeError(f"ffmpeg trim failed: {err}")
    return str(out)


@dataclass
class SpotlightOptions:
    """Toggles for Trace-style Always-on Spotlight export."""
    spotlight_ring: bool = True
    name_label: bool = True
    playercam: bool = False
    scorebug: bool = False
    player_name: Optional[str] = None
    model: str = "yolov8s.pt"

    def to_dict(self) -> Dict:
        return {
            "spotlight_ring": bool(self.spotlight_ring),
            "name_label": bool(self.name_label),
            "playercam": bool(self.playercam),
            "scorebug": bool(self.scorebug),
            "player_name": self.player_name,
            "model": self.model or "yolov8s.pt",
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict]) -> "SpotlightOptions":
        data = data or {}
        return cls(
            spotlight_ring=bool(data.get("spotlight_ring", True)),
            name_label=bool(data.get("name_label", True)),
            playercam=bool(data.get("playercam", False)),
            scorebug=bool(data.get("scorebug", False)),
            player_name=(str(data["player_name"]).strip() or None) if data.get("player_name") else None,
            model=str(data.get("model") or "yolov8s.pt"),
        )
