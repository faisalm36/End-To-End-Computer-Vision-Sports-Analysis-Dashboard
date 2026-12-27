"""Highlight clip trimming for PlayerFocus tracks (browser-playable H.264 MP4s)."""
from __future__ import annotations

import json
import logging
import math
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from tracking import absolute, job_dir, rel

log = logging.getLogger("highlights")


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg not found on PATH")
    return exe


def highlight_dir(track_id: int) -> Path:
    return job_dir(track_id) / "highlights"


def suggest_from_frames(frames: list[dict], fps: float) -> list[dict]:
    """Lightweight sprint/high-speed suggestions from normalised track frames (no OpenCV)."""
    if not frames or fps <= 0:
        return []
    speeds: list[Optional[float]] = [None] * len(frames)
    prev = None
    for i, f in enumerate(frames):
        bbox = f.get("bbox")
        if not bbox or f.get("state") == "lost":
            continue
        if prev is None:
            prev = i
            continue
        pb = frames[prev].get("bbox")
        if not pb:
            prev = i
            continue
        dt = max(1e-3, (i - prev) / fps)
        # normalised [x,y,w,h]
        cx = (bbox[0] + bbox[2] / 2) - (pb[0] + pb[2] / 2)
        cy = (bbox[1] + bbox[3] / 2) - (pb[1] + pb[3] / 2)
        speeds[i] = math.hypot(cx, cy) / dt
        prev = i
    valid = [s for s in speeds if s is not None]
    if len(valid) < 5:
        return []
    valid_sorted = sorted(valid)
    threshold = valid_sorted[max(0, int(len(valid_sorted) * 0.9) - 1)]
    if threshold <= 0:
        return []
    runs = []
    start = None
    peak = 0.0
    for i, s in enumerate(speeds):
        hot = s is not None and s >= threshold
        if hot:
            if start is None:
                start, peak = i, s
            else:
                peak = max(peak, s)
        elif start is not None:
            runs.append((start, i - 1, peak))
            start = None
    if start is not None:
        runs.append((start, len(speeds) - 1, peak))
    duration = len(frames) / fps
    out = []
    for a, b, peak in runs:
        t0 = max(0.0, a / fps - 0.6)
        t1 = min(duration, (b + 1) / fps + 0.6)
        if t1 - t0 < 1.5:
            mid = (t0 + t1) / 2
            t0, t1 = max(0.0, mid - 0.75), min(duration, mid + 0.75)
        if t1 - t0 > 6.0:
            t1 = t0 + 6.0
        kind = "sprint" if peak >= threshold * 1.15 else "high_speed"
        out.append({
            "start_t": round(t0, 3),
            "end_t": round(t1, 3),
            "kind": kind,
            "score": round(peak / max(threshold, 1e-6), 3),
            "label": "Sprint burst" if kind == "sprint" else "High-speed moment",
        })
    out.sort(key=lambda s: s["score"], reverse=True)
    picked = []
    for s in out:
        if any(not (s["end_t"] <= p["start_t"] or s["start_t"] >= p["end_t"]) for p in picked):
            continue
        picked.append(s)
        if len(picked) >= 5:
            break
    picked.sort(key=lambda s: s["start_t"])
    return picked


def load_suggestions(track_out_dir: Path, frames_doc: Optional[dict] = None) -> list[dict]:
    path = track_out_dir / "highlight_suggestions.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text())
            sug = data.get("suggestions") if isinstance(data, dict) else data
            if isinstance(sug, list):
                return sug
        except ValueError:
            pass
    if frames_doc and isinstance(frames_doc.get("frames"), list):
        return suggest_from_frames(frames_doc["frames"], float(frames_doc.get("fps") or 30))
    return []


def trim_clip(source_mp4: Path, dest_mp4: Path, start_t: float, end_t: float) -> Path:
    """Cut [start_t, end_t] to H.264 yuv420p +faststart for native <video> playback."""
    if end_t <= start_t:
        raise ValueError("end_t must be greater than start_t")
    dest_mp4.parent.mkdir(parents=True, exist_ok=True)
    duration = end_t - start_t
    cmd = [
        _ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start_t:.3f}",
        "-i", str(source_mp4),
        "-t", f"{duration:.3f}",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "veryfast",
        "-crf", "23",
        "-movflags", "+faststart",
        "-an",
        str(dest_mp4),
    ]
    # Prefer libx264; fall back to whatever the tracking stub encoder uses
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=180)
        if r.returncode != 0 or not dest_mp4.is_file() or dest_mp4.stat().st_size == 0:
            # Retry without explicit libx264 (some environments only have videotoolbox/openh264)
            from tracking import _h264_args
            cmd2 = [
                _ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{start_t:.3f}", "-i", str(source_mp4),
                "-t", f"{duration:.3f}",
                *_h264_args(),
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                "-an",
                str(dest_mp4),
            ]
            r = subprocess.run(cmd2, capture_output=True, timeout=180)
            if r.returncode != 0 or not dest_mp4.is_file() or dest_mp4.stat().st_size == 0:
                err = (r.stderr or b"").decode("utf-8", errors="replace")[-400:]
                raise RuntimeError(f"ffmpeg trim failed: {err}")
    except FileNotFoundError as exc:
        raise RuntimeError("ffmpeg not found") from exc
    return dest_mp4
