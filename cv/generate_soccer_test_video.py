#!/usr/bin/env python3
"""Generate a test soccer video with player-like figures that YOLO can detect."""

import cv2
import numpy as np
from pathlib import Path

def generate_soccer_test_video(output_path: str, duration: float = 3.0, fps: int = 30):
    """Generate a test video with moving player-like figures.
    
    Args:
        output_path: Output video path
        duration: Duration in seconds
        fps: Frames per second
    """
    width, height = 1280, 720
    total_frames = int(duration * fps)
    
    # Create video writer
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(output_path, fourcc, fps, (width, height))
    
    if not writer.isOpened():
        raise RuntimeError(f"Failed to open video writer: {output_path}")
    
    print(f"Generating test soccer video: {output_path}")
    print(f"Duration: {duration}s, FPS: {fps}, Total frames: {total_frames}")
    
    # Create pitch background (green)
    pitch_color = (60, 180, 75)  # BGR green
    
    for frame_idx in range(total_frames):
        # Create green pitch background
        frame = np.full((height, width, 3), pitch_color, dtype=np.uint8)
        
        # Draw pitch lines
        cv2.line(frame, (width // 2, 0), (width // 2, height), (255, 255, 255), 2)
        cv2.rectangle(frame, (50, 50), (width - 50, height - 50), (255, 255, 255), 2)
        
        # Draw moving players (human-like figures that YOLO can detect)
        # Player 1: Moving right
        player1_x = 200 + frame_idx * 5
        player1_y = height // 2
        draw_player_figure(frame, player1_x, player1_y, (0, 0, 255))  # Red team
        
        # Player 2: Moving left
        player2_x = width - 200 - frame_idx * 3
        player2_y = height // 2 + 100
        draw_player_figure(frame, player2_x, player2_y, (255, 0, 0))  # Blue team
        
        # Player 3: Moving up-right diagonal
        player3_x = 400 + frame_idx * 4
        player3_y = 500 - frame_idx * 2
        draw_player_figure(frame, player3_x, player3_y, (0, 0, 255))  # Red team
        
        # Player 4: Stationary goalkeeper
        player4_x = 100
        player4_y = height // 2
        draw_player_figure(frame, player4_x, player4_y, (200, 200, 0))  # Goalkeeper
        
        # Player 5: Moving in circle
        angle = frame_idx * 0.1
        player5_x = int(width // 2 + 200 * np.cos(angle))
        player5_y = int(height // 2 + 200 * np.sin(angle))
        draw_player_figure(frame, player5_x, player5_y, (255, 0, 0))  # Blue team
        
        writer.write(frame)
    
    writer.release()
    print(f"✓ Test video generated: {output_path}")
    print(f"  Players: 5 moving figures that YOLO should detect")

def draw_player_figure(frame, x, y, color):
    """Draw a human-like figure that resembles a person.
    
    Args:
        frame: Video frame
        x, y: Center position
        color: BGR color tuple
    """
    # Make figures human-proportioned
    head_radius = 15
    body_height = 40
    body_width = 25
    leg_length = 30
    arm_length = 25
    
    # Head (circle)
    cv2.circle(frame, (x, y - body_height - head_radius), head_radius, color, -1)
    cv2.circle(frame, (x, y - body_height - head_radius), head_radius, (0, 0, 0), 2)
    
    # Body (rectangle)
    cv2.rectangle(
        frame,
        (x - body_width // 2, y - body_height),
        (x + body_width // 2, y),
        color,
        -1
    )
    
    # Legs
    cv2.line(frame, (x - body_width // 4, y), (x - body_width // 4, y + leg_length), color, 8)
    cv2.line(frame, (x + body_width // 4, y), (x + body_width // 4, y + leg_length), color, 8)
    
    # Arms
    cv2.line(frame, (x, y - body_height + 10), (x - arm_length, y - body_height + 20), color, 6)
    cv2.line(frame, (x, y - body_height + 10), (x + arm_length, y - body_height + 20), color, 6)
    
    # Add shadow for realism
    shadow_color = (40, 120, 50)
    cv2.ellipse(frame, (x, y + leg_length + 5), (body_width, 10), 0, 0, 360, shadow_color, -1)

if __name__ == '__main__':
    output_dir = Path(__file__).parent / "outputs"
    output_dir.mkdir(exist_ok=True)
    output_path = str(output_dir / "soccer_test_with_players.mp4")
    
    generate_soccer_test_video(output_path, duration=3.0, fps=30)
