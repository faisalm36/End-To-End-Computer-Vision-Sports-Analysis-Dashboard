#!/usr/bin/env python3
"""CLI for rendering distance scorebug on videos."""

import argparse
import sys
import json
from pathlib import Path
import cv2
import numpy as np
from tqdm import tqdm

from .config import Config
from .distance_scorebug import DistanceAccumulator, ScorebugRenderer, select_target_player, get_player_label
from .calibration import HomographyTransformEnhanced
from .tracking import EnhancedTracker
from .team_classifier_enhanced import TeamClassifierEnhanced


def main():
    parser = argparse.ArgumentParser(
        description="Render live distance scorebug on soccer video"
    )
    
    parser.add_argument(
        '--video',
        type=str,
        required=True,
        help='Path to input video file'
    )
    
    parser.add_argument(
        '--out',
        type=str,
        required=True,
        help='Path to output video file'
    )
    
    parser.add_argument(
        '--calibration',
        type=str,
        default=None,
        help='Path to calibration file (JSON with pitch-to-image correspondences)'
    )
    
    parser.add_argument(
        '--player',
        type=int,
        default=None,
        help='Target player jersey number (default: longest-tracked player)'
    )
    
    parser.add_argument(
        '--track-id',
        type=int,
        default=None,
        help='Target player by track ID (alternative to --player)'
    )
    
    parser.add_argument(
        '--model',
        type=str,
        default='yolov8x.pt',
        help='Path to YOLO model weights'
    )
    
    parser.add_argument(
        '--device',
        type=str,
        default='auto',
        choices=['auto', 'cuda', 'mps', 'cpu'],
        help='Device for inference'
    )
    
    parser.add_argument(
        '--show-speed',
        action='store_true',
        help='Show current speed in scorebug'
    )
    
    parser.add_argument(
        '--position',
        type=str,
        default='bottom-left',
        choices=['bottom-left', 'bottom-right', 'top-left', 'top-right'],
        help='Scorebug position'
    )
    
    args = parser.parse_args()
    
    # Validate inputs
    video_path = Path(args.video)
    if not video_path.exists():
        print(f"Error: Video file not found: {video_path}", file=sys.stderr)
        sys.exit(1)
    
    output_path = Path(args.out)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Load config
    print("Initializing pipeline...")
    config = Config(calibration_path=args.calibration, use_default_if_missing=True)
    
    # Initialize homography (optional)
    homography = None
    calibration_source = "none"
    has_calibration = False
    
    if config.image_points and config.pitch_points:
        try:
            homography = HomographyTransformEnhanced(
                image_points=config.image_points,
                pitch_points=config.pitch_points,
                pitch_width_m=config.PITCH_WIDTH_M,
                pitch_length_m=config.PITCH_LENGTH_M
            )
            calibration_source = config.calibration_source or "default"
            has_calibration = True
            print(f"Using calibration: {calibration_source}")
        except Exception as e:
            print(f"Warning: Failed to initialize calibration: {e}", file=sys.stderr)
            print("Continuing without calibration - distances will be estimated from image space", file=sys.stderr)
    else:
        print("Warning: No calibration available - distances will be estimated from image space", file=sys.stderr)
    
    # Initialize tracker (for detection only, no ball tracking needed)
    print("Initializing tracker...")
    tracker = EnhancedTracker(
        model_path=args.model,
        person_conf=config.PERSON_CONF_THRESHOLD,
        ball_conf=config.BALL_CONF_THRESHOLD,
        iou_threshold=config.IOU_THRESHOLD,
        device=args.device,
        tracker='botsort'
    )
    
    # Open video
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        print(f"Error: Cannot open video: {video_path}", file=sys.stderr)
        sys.exit(1)
    
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    
    print(f"Video: {total_frames} frames @ {fps} FPS, {width}x{height}")
    
    # Initialize distance accumulator
    # If no calibration, use normalized image dimensions as pseudo-pitch
    if has_calibration:
        pitch_length = config.PITCH_LENGTH_M
        pitch_width = config.PITCH_WIDTH_M
    else:
        # Use image dimensions normalized to ~100m equivalent for estimation
        pitch_length = 100.0
        pitch_width = 100.0 * (height / width) if width > 0 else 68.0
    
    accumulator = DistanceAccumulator(
        fps=fps,
        max_speed_ms=11.0,
        smoothing_window=3,
        pitch_length_m=pitch_length,
        pitch_width_m=pitch_width
    )
    
    # Initialize scorebug renderer
    scale_factor = max(1.0, height / 1080.0)  # Scale for resolution
    renderer = ScorebugRenderer(
        video_width=width,
        video_height=height,
        position=args.position,
        scale_factor=scale_factor,
        estimated=not has_calibration
    )
    
    # Try H.264 encoding (browser-compatible), fall back to mp4v then transcode
    used_h264 = False
    temp_output = None
    
    try:
        fourcc = cv2.VideoWriter_fourcc(*'avc1')  # H.264
        writer = cv2.VideoWriter(str(output_path), fourcc, fps, (width, height))
        if not writer.isOpened():
            raise RuntimeError("avc1 codec not available")
        print("Using H.264 (avc1) encoding")
        used_h264 = True
    except:
        print("H.264 not available in OpenCV, using mp4v (will transcode to H.264 if ffmpeg available)")
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        temp_output = output_path.with_suffix('.temp.mp4')
        writer = cv2.VideoWriter(str(temp_output), fourcc, fps, (width, height))
        used_h264 = False
    
    if not writer.isOpened():
        print(f"Error: Cannot open output video writer", file=sys.stderr)
        sys.exit(1)
    
    # First pass: collect all detections to select target player
    print("Pass 1: Detecting and tracking players...")
    detections = []
    frame_idx = 0
    
    pbar = tqdm(total=total_frames, desc="Detecting")
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        
        timestamp = frame_idx / fps
        
        # Detect and track
        persons, _ = tracker.detect_and_track(frame, frame_idx, imgsz=config.DEFAULT_IMGSZ)
        
        for person in persons:
            track_id = person['track_id']
            bbox = person['bbox']
            
            # Transform to pitch coordinates (foot position) or use normalized image space
            if homography:
                pitch_coords = homography.transform_foot_position(bbox)
            else:
                # Fallback: use normalized image coordinates
                foot_x = (bbox[0] + bbox[2]) / 2.0 / width
                foot_y = bbox[3] / height
                pitch_coords = (foot_x * pitch_length, foot_y * pitch_width)
            
            if pitch_coords:
                detection = {
                    'frame': frame_idx,
                    'timestamp': timestamp,
                    'track_id': track_id,
                    'class': 'player',
                    'bbox': bbox,
                    'pitch_x': pitch_coords[0],
                    'pitch_y': pitch_coords[1]
                }
                detections.append(detection)
        
        frame_idx += 1
        pbar.update(1)
    
    pbar.close()
    cap.release()
    
    if not detections:
        print("Error: No players detected in video", file=sys.stderr)
        sys.exit(1)
    
    # Select target player
    target_track_id = select_target_player(
        detections,
        target_track_id=args.track_id,
        target_jersey=args.player,
        homography=homography
    )
    
    if target_track_id is None:
        print("Error: Could not select target player", file=sys.stderr)
        if args.player:
            print(f"No player found with jersey number {args.player}", file=sys.stderr)
        sys.exit(1)
    
    player_label = get_player_label(target_track_id, detections)
    print(f"Target player: {player_label} (track_id={target_track_id})")
    
    # Classify teams if we have enough data
    print("Pass 2: Classifying teams...")
    team_classifier = TeamClassifierEnhanced(
        n_teams=2,
        early_frames_count=min(300, total_frames),
        kit_colours=None,
        use_siglip=False
    )
    
    # Collect team colors from early frames
    cap = cv2.VideoCapture(str(video_path))
    for frame_idx in range(min(300, total_frames)):
        ret, frame = cap.read()
        if not ret:
            break
        
        frame_dets = [d for d in detections if d['frame'] == frame_idx]
        for det in frame_dets:
            team_classifier.add_observation(det['track_id'], frame, det['bbox'])
    
    cap.release()
    
    # Fit team classifier
    if len(team_classifier.track_colors) > 0:
        team_classifier.fit_teams()
        if team_classifier.fitted:
            team_classifier.assign_teams()
    
    # Third pass: render with full annotations
    print("Pass 3: Rendering with annotations and scorebug...")
    cap = cv2.VideoCapture(str(video_path))
    
    frame_idx = 0
    pbar = tqdm(total=total_frames, desc="Rendering")
    
    # Group detections by frame
    detections_by_frame = {}
    for d in detections:
        f = d['frame']
        if f not in detections_by_frame:
            detections_by_frame[f] = []
        detections_by_frame[f].append(d)
    
    # Trail for target player
    trail_positions = []
    
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        
        timestamp = frame_idx / fps
        
        # Get detections for this frame
        frame_detections = detections_by_frame.get(frame_idx, [])
        target_detection = None
        
        # Update distance accumulator and draw player markers
        for det in frame_detections:
            track_id = det['track_id']
            bbox = det['bbox']
            
            # Get team color
            team = team_classifier.get_team(track_id) if team_classifier.fitted else None
            
            # Determine color based on team
            if team == 0:
                color = (0, 0, 255)  # Red for team A
            elif team == 1:
                color = (255, 0, 0)  # Blue for team B
            else:
                color = (200, 200, 200)  # Gray for unknown
            
            # Draw ellipse at player feet
            foot_x = int((bbox[0] + bbox[2]) / 2)
            foot_y = int(bbox[3])
            
            # Ellipse size based on bbox width
            radius_x = int((bbox[2] - bbox[0]) / 2)
            radius_y = int(radius_x * 0.3)
            
            if track_id == target_track_id:
                # Target player: draw highlighted marker
                target_detection = det
                
                # Draw large yellow ellipse
                cv2.ellipse(frame, (foot_x, foot_y), (radius_x + 10, radius_y + 5), 
                           0, 0, 360, (0, 255, 255), 3)
                
                # Draw arrow/triangle above player
                arrow_tip_x = int((bbox[0] + bbox[2]) / 2)
                arrow_tip_y = int(bbox[1] - 20)
                arrow_base_y = int(bbox[1] - 5)
                arrow_width = 15
                
                triangle_pts = np.array([
                    [arrow_tip_x, arrow_tip_y],
                    [arrow_tip_x - arrow_width, arrow_base_y],
                    [arrow_tip_x + arrow_width, arrow_base_y]
                ], np.int32)
                
                cv2.fillPoly(frame, [triangle_pts], (0, 255, 255))
                cv2.polylines(frame, [triangle_pts], True, (0, 200, 200), 2)
                
                # Update trail
                trail_positions.append((foot_x, foot_y))
                if len(trail_positions) > 15:
                    trail_positions.pop(0)
            else:
                # Other players: draw team-colored ellipse
                cv2.ellipse(frame, (foot_x, foot_y), (radius_x, radius_y), 
                           0, 0, 360, color, 2)
        
        # Draw fading trail for target
        if len(trail_positions) > 1:
            for i in range(len(trail_positions) - 1):
                alpha = (i + 1) / len(trail_positions)
                trail_color = (0, int(255 * alpha), int(255 * alpha))
                thickness = max(1, int(3 * alpha))
                cv2.line(frame, trail_positions[i], trail_positions[i + 1], 
                        trail_color, thickness)
        
        # Update distance accumulator
        if target_detection:
            distance_m = accumulator.add_position(
                target_track_id,
                target_detection['pitch_x'],
                target_detection['pitch_y'],
                timestamp
            )
        else:
            # Player not visible, hold distance
            distance_m = accumulator.get_distance(target_track_id)
        
        # Get speed if requested
        speed_ms = None
        if args.show_speed and target_detection:
            speed_ms = accumulator.get_speed(target_track_id)
        
        # Render distance scorebug
        frame = renderer.render(
            frame,
            player_label,
            distance_m,
            speed_ms
        )
        
        writer.write(frame)
        frame_idx += 1
        pbar.update(1)
    
    pbar.close()
    cap.release()
    writer.release()
    
    # Transcode to H.264 if we used mp4v
    if not used_h264 and temp_output and temp_output.exists():
        print("\nTranscoding to H.264 for browser compatibility...")
        try:
            import subprocess
            import shutil
            
            # Try to find ffmpeg
            ffmpeg_path = shutil.which('ffmpeg')
            if not ffmpeg_path:
                # Try imageio-ffmpeg
                try:
                    import imageio_ffmpeg
                    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
                except ImportError:
                    ffmpeg_path = None
            
            if ffmpeg_path:
                result = subprocess.run([
                    ffmpeg_path, '-y', '-i', str(temp_output),
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                    '-preset', 'medium', '-crf', '23',
                    '-movflags', '+faststart',
                    str(output_path)
                ], capture_output=True, text=True, timeout=600)
                
                if result.returncode == 0:
                    temp_output.unlink()
                    print("✓ Transcoded to H.264")
                else:
                    print(f"Warning: Transcoding failed, keeping mp4v version: {result.stderr[:200]}")
                    temp_output.rename(output_path)
            else:
                print("Warning: ffmpeg not found, keeping mp4v version (may not play in all browsers)")
                temp_output.rename(output_path)
        except Exception as e:
            print(f"Warning: Transcoding error: {e}, keeping mp4v version")
            if temp_output.exists():
                temp_output.rename(output_path)
    
    # Print final stats
    final_distance = accumulator.get_distance(target_track_id)
    print(f"\n✓ Scorebug video saved: {output_path}")
    print(f"Final distance: {final_distance / 1000.0:.2f} km")
    
    # Save metadata
    meta_path = output_path.with_suffix('.json')
    metadata = {
        'video_path': str(video_path),
        'output_path': str(output_path),
        'target_player': player_label,
        'target_track_id': target_track_id,
        'final_distance_m': round(final_distance, 1),
        'final_distance_km': round(final_distance / 1000.0, 2),
        'fps': fps,
        'total_frames': total_frames,
        'calibration': calibration_source,
        'has_calibration': has_calibration,
        'estimated': not has_calibration
    }
    with open(meta_path, 'w') as f:
        json.dump(metadata, f, indent=2)
    print(f"Metadata saved: {meta_path}")


if __name__ == '__main__':
    main()
