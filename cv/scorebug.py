#!/usr/bin/env python3
"""CLI for rendering distance scorebug on videos.

Single-player focus: tracks one target player through ID switches and occlusions.
Distance starts at 0.0 on first frame, accumulates continuously to final total.
"""

import argparse
import sys
import json
from pathlib import Path
import cv2
import numpy as np
from tqdm import tqdm

from .config import Config
from .distance_scorebug import (
    DistanceAccumulator,
    ScorebugRenderer,
    select_target_player,
    get_player_label,
    load_match_info,
    write_telemetry_json,
)
from .calibration import HomographyTransformEnhanced
from .tracking import EnhancedTracker


def main():
    parser = argparse.ArgumentParser(
        description="Render live distance scorebug on soccer video (single-player focus)"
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
        '--position',
        type=str,
        default='bottom-left',
        choices=['bottom-left', 'bottom-right', 'top-left', 'top-right'],
        help='Scorebug position'
    )
    
    parser.add_argument(
        '--metadata-out',
        type=str,
        default=None,
        help='Output path for metadata JSON (player, final distance, max speed)'
    )

    parser.add_argument(
        '--telemetry-out',
        type=str,
        default=None,
        help='Output path for per-frame per-track telemetry JSON (interactive overlay)'
    )

    parser.add_argument(
        '--match-info',
        type=str,
        default=None,
        help=(
            "Path to match-info.json for the burned-in bar. Schema: "
            "{home_short|home_name, away_short|away_name (max 4 chars), "
            "home_color, away_color (#RRGGBB), home_score, away_score, "
            "period (1H|2H|ET|PEN), clock_offset_s}. "
            "Defaults: HOME/AWAY, #1d4ed8/#dc2626, 0-0, 1H, offset 0. "
            "Clock = clock_offset_s + video time (MM:SS)."
        ),
    )
    
    args = parser.parse_args()
    match_info = load_match_info(args.match_info)
    
    # Validate inputs
    video_path = Path(args.video)
    if not video_path.exists():
        print(f"Error: Video file not found: {video_path}", file=sys.stderr)
        sys.exit(1)
    
    output_path = Path(args.out)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Load config
    print("Initializing pipeline...")
    
    # Auto-detect device
    device = args.device
    if device == 'auto':
        try:
            import torch
            if torch.cuda.is_available():
                device = 'cuda'
            elif torch.backends.mps.is_available():
                device = 'mps'
            else:
                device = 'cpu'
        except ImportError:
            device = 'cpu'
    
    print(f"Using device: {device}")
    
    # Load calibration (optional)
    config = Config(calibration_path=args.calibration, use_default_if_missing=True)
    has_calibration = False
    homography = None
    
    if config.image_points and config.pitch_points:
        try:
            homography = HomographyTransformEnhanced(
                image_points=config.image_points,
                pitch_points=config.pitch_points,
                pitch_length_m=config.PITCH_LENGTH_M,
                pitch_width_m=config.PITCH_WIDTH_M
            )
            has_calibration = True
            print(f"✓ Loaded calibration: {args.calibration}")
        except Exception as e:
            print(f"Warning: Calibration failed: {e}")
            print("Will use normalized image space (marked as estimated)")
    else:
        print("No calibration provided, using normalized image space (marked as estimated)")
    
    # Open video
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        print(f"Error: Cannot open video: {video_path}", file=sys.stderr)
        sys.exit(1)
    
    fps = cap.get(cv2.CAP_PROP_FPS)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    pitch_length = config.PITCH_LENGTH_M
    pitch_width = config.PITCH_WIDTH_M
    
    print(f"Video: {width}x{height} @ {fps:.1f} fps, {total_frames} frames")
    
    # Initialize tracking
    print("Running detection and tracking...")
    tracker = EnhancedTracker(
        model_path=args.model,
        person_conf=0.3,
        device=device
    )
    
    # Pass 1: Detect and track all players, collect detections
    all_detections = []  # frame_idx -> list of detections
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    
    # Track calibration rejection rate
    calibration_rejected_count = 0
    calibration_total_points = 0
    use_estimated = not has_calibration  # Start with estimated if no calibration
    
    # Camera motion compensation (for estimated mode)
    prev_gray = None
    camera_transforms = []  # Accumulated camera transforms per frame
    accumulated_transform = np.eye(3, dtype=np.float32)  # Identity initially
    
    for frame_idx in tqdm(range(total_frames), desc="Pass 1: Detection & tracking"):
        ret, frame = cap.read()
        if not ret:
            break
        
        # Estimate camera motion (for estimated mode, to stabilize reference frame)
        frame_transform = np.eye(3, dtype=np.float32)
        if use_estimated and prev_gray is not None:
            # Downscale for speed
            scale_factor_motion = 0.25
            small_frame = cv2.resize(frame, None, fx=scale_factor_motion, fy=scale_factor_motion)
            gray = cv2.cvtColor(small_frame, cv2.COLOR_BGR2GRAY)
            
            # Detect and track
            persons, ball = tracker.detect_and_track(frame, frame_idx, imgsz=1280)
            
            # Create mask: exclude person bboxes from optical flow
            mask = np.ones(gray.shape, dtype=np.uint8) * 255
            for det in persons:
                x1, y1, x2, y2 = det['bbox']
                # Scale bbox to downscaled frame
                x1_s = int(x1 * scale_factor_motion)
                y1_s = int(y1 * scale_factor_motion)
                x2_s = int(x2 * scale_factor_motion)
                y2_s = int(y2 * scale_factor_motion)
                cv2.rectangle(mask, (x1_s, y1_s), (x2_s, y2_s), 0, -1)
            
            # Find good features to track (background only)
            prev_pts = cv2.goodFeaturesToTrack(prev_gray, maxCorners=200, qualityLevel=0.01, 
                                              minDistance=10, mask=mask, blockSize=3)
            
            if prev_pts is not None and len(prev_pts) > 10:
                # Track features with Lucas-Kanade
                curr_pts, status, _ = cv2.calcOpticalFlowPyrLK(prev_gray, gray, prev_pts, None)
                
                # Filter good matches
                good_prev = prev_pts[status == 1]
                good_curr = curr_pts[status == 1]
                
                if len(good_prev) >= 4:
                    # Estimate affine transform with RANSAC
                    transform_2x3, inliers = cv2.estimateAffinePartial2D(
                        good_prev, good_curr, method=cv2.RANSAC, ransacReprojThreshold=3.0
                    )
                    
                    if transform_2x3 is not None:
                        # Convert to 3x3 homogeneous
                        frame_transform = np.vstack([transform_2x3, [0, 0, 1]]).astype(np.float32)
                        # Scale back to full resolution
                        frame_transform[0, 2] /= scale_factor_motion
                        frame_transform[1, 2] /= scale_factor_motion
            
            prev_gray = gray
        elif use_estimated:
            # First frame in estimated mode
            scale_factor_motion = 0.25
            small_frame = cv2.resize(frame, None, fx=scale_factor_motion, fy=scale_factor_motion)
            prev_gray = cv2.cvtColor(small_frame, cv2.COLOR_BGR2GRAY)
            # Detect and track for first frame
            persons, ball = tracker.detect_and_track(frame, frame_idx, imgsz=1280)
        else:
            # Calibrated mode: no camera compensation needed
            persons, ball = tracker.detect_and_track(frame, frame_idx, imgsz=1280)
        
        # Accumulate transform
        if use_estimated:
            accumulated_transform = accumulated_transform @ frame_transform
            camera_transforms.append(accumulated_transform.copy())
        else:
            camera_transforms.append(None)
        
        frame_dets = []
        
        for det in persons:
            x1, y1, x2, y2 = det['bbox']
            track_id = det['track_id']
            confidence = det.get('confidence', 0.0)
            
            # Foot position (bottom-center of bbox)
            foot_x = (x1 + x2) / 2
            foot_y = y2
            
            # Apply camera stabilization in estimated mode
            stabilized_foot_x, stabilized_foot_y = foot_x, foot_y
            if use_estimated and camera_transforms[frame_idx] is not None:
                # Transform foot point to stabilized reference frame
                transform_inv = np.linalg.inv(camera_transforms[frame_idx])
                foot_homogeneous = np.array([foot_x, foot_y, 1.0])
                stabilized_homogeneous = transform_inv @ foot_homogeneous
                stabilized_foot_x = stabilized_homogeneous[0] / stabilized_homogeneous[2]
                stabilized_foot_y = stabilized_homogeneous[1] / stabilized_homogeneous[2]
            
            # Map to pitch coordinates
            pitch_coords = None
            if has_calibration and not use_estimated:
                pitch_coords = homography.transform_point(foot_x, foot_y)
                calibration_total_points += 1
                if pitch_coords is None:
                    calibration_rejected_count += 1
            
            if pitch_coords is None:
                # Fallback to normalized image space, using stabilized coords in estimated mode
                use_x = stabilized_foot_x if use_estimated else foot_x
                use_y = stabilized_foot_y if use_estimated else foot_y
                pitch_x = (use_x / width) * pitch_length
                pitch_y = (use_y / height) * pitch_width
            else:
                pitch_x, pitch_y = pitch_coords
            
            frame_dets.append({
                'track_id': track_id,
                'bbox': [x1, y1, x2, y2],
                'foot': (foot_x, foot_y),  # Original for rendering
                'pitch': (pitch_x, pitch_y),  # Stabilized for distance
                'confidence': confidence,
                'frame_idx': frame_idx,
                'class': 'player'  # Mark as player for select_target_player
            })
        
        all_detections.append(frame_dets)
    
    cap.release()
    
    # Check calibration rejection rate and auto-fallback if needed
    if has_calibration and calibration_total_points > 0:
        rejection_rate = calibration_rejected_count / calibration_total_points
        if rejection_rate > 0.5:  # More than 50% rejected
            print(f"\nWarning: Calibration rejected {rejection_rate:.1%} of detections")
            print("Falling back to estimated image-space coordinates (marked as 'est.')")
            use_estimated = True
            has_calibration = False  # Switch to estimated mode
            
            # Recompute all pitch coordinates with image-space fallback
            for frame_dets in all_detections:
                for det in frame_dets:
                    foot_x, foot_y = det['foot']
                    pitch_x = (foot_x / width) * pitch_length
                    pitch_y = (foot_y / height) * pitch_width
                    det['pitch'] = (pitch_x, pitch_y)
    
    # Select target player
    print("\nSelecting target player...")
    
    # Flatten detections for select_target_player
    flat_detections = []
    for frame_dets in all_detections:
        flat_detections.extend(frame_dets)
    
    if args.track_id is not None:
        target_track_id = args.track_id
        print(f"Target: Track ID {target_track_id}")
    elif args.player is not None:
        # Need jersey number detection (not implemented here, use track_id instead)
        print(f"Warning: Jersey number selection requires jersey detection")
        print(f"Falling back to longest-tracked player")
        target_track_id = select_target_player(
            detections=flat_detections,
            target_jersey=None,
            target_track_id=None
        )
        print(f"Target: Track ID {target_track_id} (longest-tracked)")
    else:
        # Longest-tracked player
        target_track_id = select_target_player(
            detections=flat_detections,
            target_jersey=None,
            target_track_id=None
        )
        print(f"Target: Track ID {target_track_id} (longest-tracked)")
    
    # Error if no target found
    if target_track_id is None:
        print("\nERROR: No target player found in video", file=sys.stderr)
        print("No valid player detections with track IDs", file=sys.stderr)
        print("Possible causes:", file=sys.stderr)
        print("  - Video has no people visible", file=sys.stderr)
        print("  - Detection confidence too low", file=sys.stderr)
        print("  - Tracking failed to assign IDs", file=sys.stderr)
        sys.exit(1)
    
    # Pass 2: Track target player through ID switches, accumulate distance
    print("\nPass 2: Target tracking & distance accumulation...")
    
    # Initialize distance accumulator (single player)
    accumulator = DistanceAccumulator(
        fps=fps,
        max_speed_ms=11.0,
        smoothing_window=3,
        pitch_length_m=pitch_length,
        pitch_width_m=pitch_width,
        use_bbox_scaling=use_estimated,  # Use bbox-based scaling for estimated mode
        typical_player_height_m=1.75
    )
    
    # Track target through video
    target_track_map = {}  # frame_idx -> current_track_id for target
    current_target_id = target_track_id
    target_last_seen = None
    
    # Simple re-association: if target disappears, look for closest player in next frames
    for frame_idx in range(len(all_detections)):
        frame_dets = all_detections[frame_idx]
        
        # Check if current target is present
        target_det = None
        for det in frame_dets:
            if det['track_id'] == current_target_id:
                target_det = det
                break
        
        if target_det:
            # Target found with current ID
            target_track_map[frame_idx] = current_target_id
            target_last_seen = (frame_idx, target_det['pitch'])
        elif target_last_seen:
            # Target missing - try to re-acquire
            # Look for closest player within motion gate
            last_frame, last_pos = target_last_seen
            dt = (frame_idx - last_frame) / fps
            max_dist = 12.0 * dt * 1.5  # max_speed * dt * multiplier
            
            best_match = None
            best_dist = float('inf')
            
            for det in frame_dets:
                px, py = det['pitch']
                dx = px - last_pos[0]
                dy = py - last_pos[1]
                dist = np.sqrt(dx**2 + dy**2)
                
                if dist < max_dist and dist < best_dist:
                    best_match = det
                    best_dist = dist
            
            if best_match:
                # Re-acquired with new ID
                current_target_id = best_match['track_id']
                target_track_map[frame_idx] = current_target_id
                target_last_seen = (frame_idx, best_match['pitch'])
                print(f"Frame {frame_idx}: Re-acquired target (ID {target_track_id} -> {current_target_id})")
            # else: target still lost, don't add to map
    
    # Pass 3: Accumulate distance (target + all tracks) and render
    print("\nPass 3: Rendering scorebug video...")

    # Separate accumulator for ALL tracks (telemetry JSON). Same pipeline/GMC inputs
    # as the target path; does not alter target distance math.
    all_accumulator = DistanceAccumulator(
        fps=fps,
        max_speed_ms=11.0,
        smoothing_window=3,
        pitch_length_m=pitch_length,
        pitch_width_m=pitch_width,
        use_bbox_scaling=use_estimated,
        typical_player_height_m=1.75
    )
    telemetry_tracks = {}  # track_id -> list of [frame, x1,y1,x2,y2, dist_m, speed_kmh]
    
    # Initialize renderer (bottom broadcast bar + pinned telemetry card)
    scale_factor = max(1.0, height / 1080.0)
    renderer = ScorebugRenderer(
        video_width=width,
        video_height=height,
        position=args.position,
        scale_factor=scale_factor,
        estimated=use_estimated,
        match_info=match_info,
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
    
    # Re-open video for rendering
    cap = cv2.VideoCapture(str(video_path))
    
    # Track cumulative distance for target (monotonic, starts at 0.0)
    target_distance_per_frame = []  # Store distance for each frame for verification
    last_distance = 0.0  # Running distance that never decreases
    
    pbar = tqdm(total=total_frames, desc="Rendering")
    last_target_bbox = None
    for frame_idx in range(total_frames):
        ret, frame = cap.read()
        if not ret:
            break

        timestamp = frame_idx / fps
        frame_dets = all_detections[frame_idx] if frame_idx < len(all_detections) else []

        # --- All-track telemetry accumulation (same pipeline as target) ---
        for det in frame_dets:
            tid = det.get('track_id')
            if tid is None or tid <= 0:
                continue
            bbox = det['bbox']
            if use_estimated:
                foot_x, foot_y = det['foot']
                bbox_height = bbox[3] - bbox[1]
                dist_m = all_accumulator.add_position(
                    track_id=tid,
                    pitch_x=foot_x,
                    pitch_y=foot_y,
                    timestamp=timestamp,
                    bbox_height=bbox_height,
                )
            else:
                pitch_x, pitch_y = det['pitch']
                dist_m = all_accumulator.add_position(
                    track_id=tid,
                    pitch_x=pitch_x,
                    pitch_y=pitch_y,
                    timestamp=timestamp,
                )
            speed = all_accumulator.get_speed(track_id=tid)
            speed_kmh = (speed * 3.6) if speed is not None else 0.0
            telemetry_tracks.setdefault(tid, []).append([
                frame_idx,
                bbox[0], bbox[1], bbox[2], bbox[3],
                dist_m,
                speed_kmh,
            ])

        # --- Target track (unchanged distance math via remapped track_id=0) ---
        target_det = None
        if frame_idx in target_track_map:
            current_id = target_track_map[frame_idx]
            for det in frame_dets:
                if det['track_id'] == current_id:
                    target_det = det
                    break
            
            if target_det:
                if use_estimated:
                    # Use pixel coordinates and bbox height for estimated mode
                    foot_x, foot_y = target_det['foot']
                    bbox = target_det['bbox']
                    bbox_height = bbox[3] - bbox[1]  # y2 - y1
                    
                    cumulative_distance = accumulator.add_position(
                        track_id=0,
                        pitch_x=foot_x,  # Pass pixel coords
                        pitch_y=foot_y,
                        timestamp=timestamp,
                        bbox_height=bbox_height
                    )
                else:
                    # Use pitch coordinates for calibrated mode
                    pitch_x, pitch_y = target_det['pitch']
                    cumulative_distance = accumulator.add_position(
                        track_id=0,
                        pitch_x=pitch_x,
                        pitch_y=pitch_y,
                        timestamp=timestamp
                    )
                
                # Update last distance
                last_distance = cumulative_distance
                
                # Get current speed
                speed_ms = accumulator.get_speed(track_id=0)
                
                # Store distance for this frame
                target_distance_per_frame.append(cumulative_distance)
                
                # Draw target marker (yellow ellipse + arrow) ONLY when visible
                # Scale marker from bbox size for visibility on broadcast footage
                foot_x, foot_y = target_det['foot']
                bbox = target_det['bbox']
                bbox_width = bbox[2] - bbox[0]
                bbox_height = bbox[3] - bbox[1]
                last_target_bbox = tuple(bbox)
                
                foot_x, foot_y = int(foot_x), int(foot_y)
                
                # Ring at feet: 1.2x bbox width with thick lines
                ellipse_radius_x = int(bbox_width * 0.6)
                ellipse_radius_y = int(bbox_width * 0.3)
                ring_thickness = max(3, int(bbox_height * 0.08))
                cv2.ellipse(frame, (foot_x, foot_y), (ellipse_radius_x, ellipse_radius_y),
                           0, 0, 360, (0, 255, 255), ring_thickness)
                
                # Downward arrow above player: 0.6x bbox height above head
                bbox_top = bbox[1]
                arrow_tip_y = bbox_top - int(bbox_height * 0.6)
                arrow_height = int(bbox_height * 0.4)
                arrow_width = int(bbox_width * 0.4)
                arrow_thickness = max(3, int(bbox_height * 0.08))
                
                triangle_pts = np.array([
                    [foot_x, arrow_tip_y],  # tip
                    [foot_x - arrow_width, arrow_tip_y - arrow_height],  # left
                    [foot_x + arrow_width, arrow_tip_y - arrow_height]  # right
                ], dtype=np.int32)
                cv2.fillPoly(frame, [triangle_pts], (0, 255, 255))
                # Outline for visibility
                cv2.polylines(frame, [triangle_pts], True, (0, 200, 200), arrow_thickness)
            else:
                # Target ID in map but not found in detections
                # Hold distance from last known
                cumulative_distance = last_distance
                target_distance_per_frame.append(cumulative_distance)
                speed_ms = None
        else:
            # Target not in this frame (before first appearance or temporarily absent)
            # Hold distance from last known position
            cumulative_distance = last_distance
            target_distance_per_frame.append(cumulative_distance)
            speed_ms = None
        
        # Render broadcast bar + pinned telemetry card (follows target when visible)
        # Use original target_track_id for a stable label across re-acquisitions.
        player_label = get_player_label(target_track_id, flat_detections)
        frame = renderer.render(
            frame=frame,
            player_label=player_label,
            distance_m=cumulative_distance,
            speed_ms=speed_ms,
            match_info=match_info,
            video_time_s=timestamp,
            telemetry_bbox=tuple(target_det['bbox']) if target_det else last_target_bbox,
            show_telemetry=True,
        )
        
        writer.write(frame)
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
    final_distance = accumulator.get_distance(track_id=0)
    max_speed = accumulator.get_max_speed(track_id=0)
    max_speed_kmh = max_speed * 3.6
    
    print(f"\n✓ Scorebug video saved: {output_path}")
    print(f"Target player: Track ID {target_track_id}")
    print(f"Final distance: {final_distance:.1f} m ({final_distance / 1000.0:.2f} km)")
    print(f"Max speed: {max_speed_kmh:.1f} km/h")
    
    # Verify distance is monotonic
    if target_distance_per_frame:
        is_monotonic = all(target_distance_per_frame[i] <= target_distance_per_frame[i+1]
                          for i in range(len(target_distance_per_frame)-1))
        starts_at_zero = abs(target_distance_per_frame[0]) < 0.001
        last_matches_final = abs(target_distance_per_frame[-1] - final_distance) < 0.001
        
        print(f"\nVerification:")
        print(f"  Distance starts at 0.0: {starts_at_zero} (actual: {target_distance_per_frame[0]:.3f} m)")
        print(f"  Distance is monotonic: {is_monotonic}")
        print(f"  Last frame == final: {last_matches_final} (last: {target_distance_per_frame[-1]:.1f} m, final: {final_distance:.1f} m)")
    
    # Save metadata
    if args.metadata_out:
        metadata = {
            'target_track_id': target_track_id,
            'target_player': target_track_id,  # frontend alias
            'final_distance_m': final_distance,
            'final_distance_km': final_distance / 1000.0,
            'max_speed_ms': max_speed,
            'max_speed_kmh': max_speed_kmh,
            'estimated': use_estimated,
            'frames_tracked': len([f for f in range(total_frames) if f in target_track_map]),
            'total_frames': total_frames,
            'fps': fps,
            'width': width,
            'height': height,
        }
        
        with open(args.metadata_out, 'w') as f:
            json.dump(metadata, f, indent=2)
        
        print(f"✓ Metadata saved: {args.metadata_out}")

    # Per-frame telemetry for ALL tracks (interactive React overlay)
    telemetry_path = args.telemetry_out
    if telemetry_path is None and args.metadata_out:
        # Default next to metadata when not specified
        telemetry_path = str(Path(args.metadata_out).with_name("scorebug_telemetry.json"))
    if telemetry_path:
        write_telemetry_json(
            telemetry_path,
            fps=fps,
            width=width,
            height=height,
            target_track_id=target_track_id,
            tracks=telemetry_tracks,
            estimated=use_estimated,
            min_duration_s=1.0,
        )
        print(f"✓ Telemetry saved: {telemetry_path}")


if __name__ == '__main__':
    main()
