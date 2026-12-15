"""Distance scorebug video generation for backend integration."""
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Optional

from config import BASE_DIR, settings
from models import MatchVideo

log = logging.getLogger("scorebug")


def generate_scorebug_video(
    video: MatchVideo,
    output_dir: Path,
    target_jersey: Optional[int] = None,
    target_track_id: Optional[int] = None,
    output_path: Optional[Path] = None,
    metadata_path: Optional[Path] = None,
    telemetry_path: Optional[Path] = None,
) -> tuple[Optional[Path], Optional[str]]:
    """Generate distance scorebug video for a processed match video.
    
    Args:
        video: MatchVideo instance (must be processing_status='done')
        output_dir: Directory containing pipeline outputs (tracking_detections.json, etc.)
        target_jersey: Optional jersey number to track
        target_track_id: Optional track ID to track
        output_path: Optional custom output path (for atomic replace during regenerate)
        metadata_path: Optional custom metadata path (for atomic replace during regenerate)
        telemetry_path: Optional custom telemetry JSON path (atomic replace during regenerate)
    
    Returns:
        (Path to generated scorebug video or None, error message or None)
    """
    if video.processing_status != "done":
        error_msg = "Video processing not complete"
        log.warning("Video %s not done, skipping scorebug generation", video.video_id)
        return None, error_msg
    
    # Get source video path
    src_video = Path(video.file_path)
    if not src_video.is_absolute():
        src_video = BASE_DIR / src_video
    
    if not src_video.exists():
        error_msg = f"Source video not found: {src_video}"
        log.error(error_msg)
        return None, error_msg
    
    # Check if calibration exists (but allow generation without calibration)
    meta = json.loads(video.pipeline_meta) if video.pipeline_meta else {}
    calibration_path = meta.get("calibration")
    
    # Output paths (use provided or default)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    scorebug_video = output_path if output_path else (output_dir / "scorebug.mp4")
    final_metadata_path = metadata_path if metadata_path else (output_dir / "scorebug_metadata.json")
    final_telemetry_path = telemetry_path if telemetry_path else (output_dir / "scorebug_telemetry.json")
    match_info_path = output_dir / "match-info.json"
    
    # Build command using same approach as main pipeline
    from pipeline import repo_root
    
    root = repo_root()
    
    # Use CV_PYTHON if set, otherwise sys.executable
    python_exe = settings.CV_PYTHON or _find_python_in_cv_venv(root)
    
    cmd = [
        python_exe,
        "-m", "cv.scorebug",
        "--video", str(src_video),
        "--out", str(scorebug_video),
        "--metadata-out", str(final_metadata_path),
        "--telemetry-out", str(final_telemetry_path),
        "--position", "bottom-left"
    ]

    # Pass match branding/clock into the burned-in export when present
    if match_info_path.exists():
        cmd.extend(["--match-info", str(match_info_path)])
    
    # Add calibration if available
    if calibration_path and calibration_path != "none":
        cal_path = Path(calibration_path)
        if not cal_path.is_absolute():
            cal_path = root / cal_path
        
        if cal_path.exists():
            cmd.extend(["--calibration", str(cal_path)])
        else:
            log.warning("Calibration file not found: %s, proceeding without", calibration_path)
    
    # Add target selection
    if target_track_id is not None:
        cmd.extend(["--track-id", str(target_track_id)])
    elif target_jersey is not None:
        cmd.extend(["--player", str(target_jersey)])
    
    # Set device
    device = meta.get("device", settings.CV_DEVICE)
    cmd.extend(["--device", device])
    
    # Set model path
    model_path = meta.get("model_path")
    if model_path and settings.CV_MODEL:
        cmd.extend(["--model", settings.CV_MODEL])
    elif model_path:
        cmd.extend(["--model", model_path])
    
    log.info("Generating scorebug video for video %s: %s", video.video_id, " ".join(cmd))
    
    try:
        # Use same env setup as main pipeline
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(root), env.get("PYTHONPATH", "")]))
        env.setdefault("PYTHONUNBUFFERED", "1")
        
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=600,  # 10 minutes max
            cwd=str(root),
            env=env
        )
        
        if result.returncode != 0:
            error_msg = f"Scorebug generation failed: {result.stderr[:500]}"
            log.error("Scorebug generation failed for video %s: %s", video.video_id, result.stderr)
            return None, error_msg
        
        if not scorebug_video.exists():
            error_msg = "Scorebug video file not created"
            log.error("Scorebug video not created: %s", scorebug_video)
            return None, error_msg
        
        log.info("Scorebug video generated: %s", scorebug_video)
        return scorebug_video, None
        
    except subprocess.TimeoutExpired:
        error_msg = "Scorebug generation timed out (> 10 minutes)"
        log.error("Scorebug generation timed out for video %s", video.video_id)
        return None, error_msg
    except Exception as e:
        error_msg = f"Scorebug generation error: {str(e)[:500]}"
        log.exception("Scorebug generation error for video %s", video.video_id)
        return None, error_msg


def _find_python_in_cv_venv(root: Path) -> str:
    """Find python executable in cv/venv if it exists, else return sys.executable."""
    import sys
    
    cv_venv_python = root / "cv" / "venv" / "bin" / "python3"
    if cv_venv_python.exists():
        return str(cv_venv_python)
    
    cv_venv_python = root / "cv" / "venv" / "bin" / "python"
    if cv_venv_python.exists():
        return str(cv_venv_python)
    
    return sys.executable
