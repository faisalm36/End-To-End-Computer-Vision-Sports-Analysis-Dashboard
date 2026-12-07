# End-To-End-Computer-Vision-Sports-Analysis-Dashboard

## Distance Scorebug Feature

The distance scorebug feature renders live distance tracking overlays on video frames, showing cumulative distance covered by a selected player throughout the match.

### Features

- **Real-time distance accumulation**: Tracks distance covered frame-by-frame using pitch coordinates
- **Jitter guards**: Smooths positions over multiple frames and rejects physically impossible jumps (>11 m/s)
- **Occlusion handling**: Distance holds when player leaves frame and resumes when they return
- **Speed display**: Optional current speed overlay (km/h)
- **Player selection**: Choose target by jersey number or track ID, with intelligent default (longest-tracked player)
- **Browser-compatible video**: H.264/avc1 encoding with fallback to mp4v

### CLI Usage

```bash
python -m cv.scorebug \
  --video path/to/match.mp4 \
  --out path/to/output.mp4 \
  --calibration calibration.json \
  --player 7 \
  --show-speed \
  --position bottom-left
```

**Arguments**:
- `--video`: Input video file (required)
- `--out`: Output video file (required)
- `--calibration`: Calibration file with pitch mapping (required)
- `--player`: Target player jersey number (optional, default: longest-tracked)
- `--track-id`: Target player by track ID (alternative to --player)
- `--show-speed`: Show current speed in scorebug
- `--position`: Scorebug position (bottom-left, bottom-right, top-left, top-right)
- `--model`: YOLO model weights (default: yolov8x.pt)
- `--device`: Device for inference (auto, cuda, mps, cpu)

### API Integration

#### Generate Scorebug Video

```bash
POST /api/videos/{video_id}/scorebug?target_jersey=7
```

Generates a scorebug video for the specified match. Returns 202 Accepted and processes asynchronously.

**Query Parameters**:
- `target_jersey` (optional): Jersey number to track
- `target_track_id` (optional): Track ID to track

**Response**:
```json
{
  "detail": "Scorebug generated",
  "url": "/api/videos/{video_id}/scorebug"
}
```

#### Stream Scorebug Video

```bash
GET /api/videos/{video_id}/scorebug?token={media_token}
```

Streams the generated scorebug video with range request support.

#### Get Scorebug Metadata

```bash
GET /api/videos/{video_id}/scorebug/metadata
```

Returns metadata about the scorebug video:

```json
{
  "video_path": "path/to/source.mp4",
  "output_path": "path/to/scorebug.mp4",
  "target_player": "#7",
  "target_track_id": 12,
  "final_distance_m": 10234.5,
  "final_distance_km": 10.23,
  "fps": 30.0,
  "total_frames": 54000,
  "calibration": "calibration.json"
}
```

### Frontend Integration

The scorebug video is displayed on the match dashboard page (VideoResults) after a match has been processed. Users can:

1. Click "Generate Distance Scorebug" button
2. Wait for generation (typically 1-2 minutes for a 15s clip)
3. Watch the video with live distance overlay in the browser

The scorebug shows:
- Player label (jersey number or ID)
- Cumulative distance in kilometers (1 decimal place)
- Current speed in km/h (if enabled)

### Technical Details

**Distance Calculation**:
- Uses foot position (bottom-center of bbox) for ground-level tracking
- Applies 3-frame smoothing window to reduce jitter
- Rejects segments with speed > 11 m/s (~40 km/h, physically implausible)
- Accumulates only when player is visible; holds during occlusion

**Accuracy**:
- Depends on calibration quality and camera stability
- Fixed camera yields best results
- End-of-match distance should match (or closely track) the existing total in player_match_stats

**Rendering**:
- Semi-transparent rounded box overlay (75% opacity)
- Scales with video resolution (1080p = 1.0x, 4K = 2.0x)
- Position: bottom-left by default, configurable

### Testing

Run unit tests:
```bash
python -m pytest cv/tests/test_distance_scorebug.py -v
```

Run integration test:
```bash
python -m pytest cv/tests/test_scorebug_integration.py -v
```

### Limitations

- **Requires calibration**: Cannot generate scorebug without pitch mapping
- **Fixed camera**: Moving/zooming cameras not supported (requires per-frame calibration)
- **Short clips**: Optimized for ~15 second clips; longer videos increase processing time
- **Browser compatibility**: H.264 encoding required for browser playback (falls back to mp4v if unavailable)

### Installation

No additional dependencies beyond the existing CV pipeline requirements. The scorebug module uses:
- OpenCV for rendering
- NumPy for position smoothing
- SciPy for uniform filtering

Already included in `cv/requirements.txt`.
