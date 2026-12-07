"""Distance scorebug video generation for backend integration."""
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from config import BASE_DIR, settings
from models import MatchVideo

log = logging.getLogger("scorebug")


def generate_scorebug_video(
    video: MatchVideo,
    output_dir: Path,
    target_jersey: Optional[int] = None,
    target_track_id: Optional[int] = None
) -> Optional[Path]:
    """Generate distance scorebug video for a processed match video.
    
    Args:
        video: MatchVideo instance (must be processing_status='done')
        output_dir: Directory containing pipeline outputs (tracking_detections.json, etc.)
        target_jersey: Optional jersey number to track
        target_track_id: Optional track ID to track
    
    Returns:
        Path to generated scorebug video, or None if generation failed
    """
    if video.processing_status != "done":
        log.warning("Video %s not done, skipping scorebug generation", video.video_id)
        return None
    
    # Get source video path
    src_video = Path(video.file_path)
    if not src_video.is_absolute():
        src_video = BASE_DIR / src_video
    
    if not src_video.exists():
        log.error("Source video not found: %s", src_video)
        return None
    
    # Check if calibration exists
    meta = json.loads(video.pipeline_meta) if video.pipeline_meta else {}
    calibration_path = meta.get("calibration")
    
    if not calibration_path or calibration_path == "none":
        log.warning("Video %s has no calibration, cannot generate scorebug", video.video_id)
        return None
    
    # Resolve calibration path
    cal_path = Path(calibration_path)
    if not cal_path.is_absolute():
        # Try relative to repo root
        from pipeline import repo_root
        cal_path = repo_root() / cal_path
    
    if not cal_path.exists():
        log.error("Calibration file not found: %s", calibration_path)
        return None
    
    # Output path
    scorebug_video = output_dir / "scorebug.mp4"
    scorebug_meta = output_dir / "scorebug.json"
    
    # Build command
    # Use the cv.scorebug module
    repo_root_path = repo_root() if 'repo_root' in dir() else BASE_DIR
    
    cmd = [
        sys.executable,
        "-m", "cv.scorebug",
        "--video", str(src_video),
        "--out", str(scorebug_video),
        "--calibration", str(cal_path),
        "--show-speed",
        "--position", "bottom-left"
    ]
    
    # Add target selection
    if target_track_id is not None:
        cmd.extend(["--track-id", str(target_track_id)])
    elif target_jersey is not None:
        cmd.extend(["--player", str(target_jersey)])
    
    # Set device
    device = meta.get("device", "auto")
    cmd.extend(["--device", device])
    
    # Set model path
    model_path = meta.get("model_path", "yolov8x.pt")
    cmd.extend(["--model", model_path])
    
    log.info("Generating scorebug video for video %s: %s", video.video_id, " ".join(cmd))
    
    try:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repo_root_path)
        
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=600,  # 10 minutes max
            cwd=str(repo_root_path),
            env=env
        )
        
        if result.returncode != 0:
            log.error("Scorebug generation failed for video %s: %s", video.video_id, result.stderr)
            return None
        
        if not scorebug_video.exists():
            log.error("Scorebug video not created: %s", scorebug_video)
            return None
        
        log.info("Scorebug video generated: %s", scorebug_video)
        return scorebug_video
        
    except subprocess.TimeoutExpired:
        log.error("Scorebug generation timed out for video %s", video.video_id)
        return None
    except Exception as e:
        log.exception("Scorebug generation error for video %s", video.video_id)
        return None


def repo_root() -> Path:
    """Get repository root (same logic as pipeline.py)."""
    if settings.CV_PIPELINE_PATH:
        p = Path(settings.CV_PIPELINE_PATH)
        if p.name == "run_pipeline.py":
            return p.parent.parent
        if p.name == "cv":
            return p.parent
        return p
    return BASE_DIR
