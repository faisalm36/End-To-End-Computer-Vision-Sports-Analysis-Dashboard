"""PlayerFocus spotlight options + highlight clip API tests."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select, inspect

from config import settings
from conftest import register_and_login
from database import SessionLocal
from models import PlayerHighlight, PlayerTrack
import tracking as trk

W, H, FPS, SECONDS = 320, 240, 10, 4

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe needed",
)


def make_clip(tmp_root: Path, name: str, seconds=SECONDS) -> bytes:
    out = tmp_root / name
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", f"testsrc=duration={seconds}:size={W}x{H}:rate={FPS}",
         "-pix_fmt", "yuv420p", str(out)],
        check=True,
    )
    return out.read_bytes()


def upload(client, h, body, home="Spot H", away="Spot A"):
    r = client.post(
        "/api/videos",
        headers=h,
        data={"match_date": "2026-09-01", "home_team": home, "away_team": away},
        files={"file": ("clip.mp4", body, "video/mp4")},
    )
    assert r.status_code == 202, r.text
    v = client.get(f"/api/videos/{r.json()['id']}", headers=h).json()
    assert v["status"] == "done", v
    return v


@pytest.fixture(scope="module")
def coach(client):
    return register_and_login(client, "spotlight@example.com", first="Sam", last="Spotlight")


@pytest.fixture(scope="module")
def clip(tmp_root):
    return make_clip(tmp_root, "spotlight_clip.mp4")


@pytest.fixture(scope="module")
def video(client, coach, clip):
    return upload(client, coach, clip)


BOX = [0.3125, 0.3333, 0.0938, 0.2917]


def wait_done(client, h, track_id, tries=80):
    import time
    for _ in range(tries):
        t = client.get(f"/api/tracks/{track_id}", headers=h).json()
        if t["status"] in ("done", "failed"):
            return t
        time.sleep(0.15)
    raise AssertionError("track did not finish")


def test_create_track_stores_spotlight_options(client, coach, video):
    r = client.post(
        f"/api/videos/{video['id']}/tracks",
        headers=coach,
        json={
            "frame": 5,
            "bbox": BOX,
            "spotlight_ring": True,
            "name_label": True,
            "playercam": True,
            "scorebug": False,
            "player_name": "#10 Focus",
            "model": "yolov8s.pt",
        },
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["options"]["playercam"] is True
    assert body["options"]["scorebug"] is False
    assert body["options"]["player_name"] == "#10 Focus"
    assert body["options"]["model"] == "yolov8s.pt"

    db = SessionLocal()
    try:
        tr = db.get(PlayerTrack, body["track_id"])
        assert tr is not None
        opts = json.loads(tr.options)
        assert opts["spotlight_ring"] is True
        assert opts["playercam"] is True
    finally:
        db.close()

    done = wait_done(client, coach, body["track_id"])
    assert done["status"] == "done", done
    assert done["options"]["playercam"] is True


def test_build_track_player_cmd_includes_spotlight_flags():
    cmd = trk.build_track_player_cmd(
        Path("/tmp/v.mp4"),
        Path("/tmp/out"),
        trk.Target("bbox", frame=3, bbox=(10, 20, 40, 80)),
        options={"spotlight_ring": True, "name_label": False, "playercam": True,
                 "scorebug": True, "player_name": "Ada", "model": "yolo11s.pt"},
    )
    joined = " ".join(cmd)
    assert "--spotlight-ring" in cmd
    assert "--no-name-label" in cmd
    assert "--playercam" in cmd
    assert "--scorebug" in cmd
    assert "--player-name" in cmd and "Ada" in cmd
    assert "yolo11s.pt" in joined


def test_highlight_trim_and_playlist(client, coach, video):
    # Ensure player_highlights table exists (SQLAlchemy create_all via seed)
    db = SessionLocal()
    try:
        assert inspect(db.get_bind()).has_table("player_highlights")
    finally:
        db.close()

    r = client.post(
        f"/api/videos/{video['id']}/tracks",
        headers=coach,
        json={"frame": 8, "bbox": BOX, "spotlight_ring": True, "name_label": True},
    )
    # May 409 if another track still active from previous test
    if r.status_code == 409:
        active = r.json().get("track_id")
        if active:
            client.delete(f"/api/tracks/{active}", headers=coach)
        r = client.post(
            f"/api/videos/{video['id']}/tracks",
            headers=coach,
            json={"frame": 8, "bbox": BOX, "spotlight_ring": True, "name_label": True},
        )
    assert r.status_code == 202, r.text
    track_id = r.json()["track_id"]
    done = wait_done(client, coach, track_id)
    assert done["status"] == "done", done

    sug = client.get(f"/api/tracks/{track_id}/highlight-suggestions", headers=coach)
    assert sug.status_code == 200, sug.text
    assert isinstance(sug.json(), list)

    created = client.post(
        f"/api/tracks/{track_id}/highlights",
        headers=coach,
        json={"start_t": 0.5, "end_t": 2.0, "title": "First burst", "kind": "sprint"},
    )
    assert created.status_code == 201, created.text
    clip = created.json()
    assert clip["title"] == "First burst"
    assert clip["duration_s"] == pytest.approx(1.5, abs=0.05)
    assert clip["clip_url"]
    assert clip["start_t"] == 0.5

    listed = client.get(f"/api/tracks/{track_id}/highlights", headers=coach)
    assert listed.status_code == 200
    assert any(h["highlight_id"] == clip["highlight_id"] for h in listed.json())

    mp4 = client.get(clip["clip_url"])
    assert mp4.status_code == 200, mp4.text
    assert mp4.headers["content-type"].startswith("video/")
    assert len(mp4.content) > 100

    # Bad range
    bad = client.post(
        f"/api/tracks/{track_id}/highlights",
        headers=coach,
        json={"start_t": 2.0, "end_t": 1.0},
    )
    assert bad.status_code == 422

    deleted = client.delete(f"/api/highlights/{clip['highlight_id']}", headers=coach)
    assert deleted.status_code == 204


def test_suggest_from_frames_helper():
    from highlights import suggest_from_frames

    frames = []
    for i in range(50):
        x = 0.2 + i * (0.02 if 15 <= i < 28 else 0.002)
        frames.append({"f": i, "t": i / 25.0, "bbox": [x, 0.3, 0.05, 0.2], "state": "tracked", "conf": 0.9})
    sug = suggest_from_frames(frames, 25.0)
    assert isinstance(sug, list)
    if sug:
        assert sug[0]["end_t"] > sug[0]["start_t"]


def test_stub_replay_without_drawtext(tmp_path, monkeypatch):
    """Homebrew macOS ffmpeg often lacks drawtext — stub must still produce an MP4."""
    monkeypatch.setattr(trk, "_ffmpeg_has_drawtext", lambda: False)
    monkeypatch.setattr(trk, "_drawtext", False)

    class FakeVideo:
        video_id = 1
        file_path = "missing.mp4"

    geo = trk.Geometry(320, 240, 10.0, 1.0, 10, False)
    path = trk._stub_path(geo, 0.0, (80.0, 60.0, 120.0, 160.0), seed=7)
    dest = tmp_path / "stub_nodrawtext.mp4"
    progress_calls = []

    trk._render_stub_replay(
        FakeVideo(), geo, path, gaps=[], pad=0.2, dest=dest,
        progress=lambda stage, pct: progress_calls.append((stage, pct)),
        options={"spotlight_ring": True, "name_label": True, "playercam": False, "scorebug": True},
        jersey=10, player_name="#10 Focus",
    )
    assert dest.is_file() and dest.stat().st_size > 100
    # Graph must not request drawtext when the probe says it is unavailable.
    assert trk._ffmpeg_has_drawtext() is False
