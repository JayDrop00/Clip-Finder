from __future__ import annotations

import os
from pathlib import Path

from clipfinder.db.database import connect
from clipfinder.media.toolchain import (
    detect_toolchain,
    ensure_ffmpeg_on_path,
    resolve_ffmpeg,
    resolve_ffprobe,
)


def test_migration_v2_adds_campaigns_clips_and_provider_credentials(tmp_path: Path) -> None:
    db = connect(tmp_path / "studio.sqlite")
    names = {str(row[0]) for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"campaigns", "clips", "provider_credentials"} <= names
    versions = {int(row[0]) for row in db.execute("SELECT version FROM schema_migrations")}
    assert {1, 2} <= versions

    with db:
        db.execute(
            """
            INSERT INTO campaigns(
                id, url, source_platform, title, duration, prompt, provider, model_id,
                clip_duration_preset, default_layout, default_caption_style, estimated_bytes,
                status, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "camp-1",
                "https://www.twitch.tv/videos/12345",
                "twitch",
                "Late Night Ranked",
                7200.0,
                "funny moments",
                "gemini",
                "gemini-2.5-flash",
                "standard_30_60",
                "auto",
                "hormozi_pop",
                220_000_000,
                "queued",
                "2026-12-04T00:00:00Z",
            ),
        )
        db.execute(
            """
            INSERT INTO clips(
                id, campaign_id, title, start, end, hook_score, reason, transcript_text,
                word_timings_json, detected_layout, active_layout, crop_boxes_json,
                caption_style, caption_chunk_size, status, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "clip-1",
                "camp-1",
                "1v5 Clutch",
                120.0,
                165.0,
                96.0,
                "Loud scream + immediate hook",
                "No shot he hit that!",
                "[]",
                "gaming_split_cam",
                "gaming_split_cam",
                "{}",
                "hormozi_pop",
                2,
                "ready",
                "2026-12-04T00:00:00Z",
                "2026-12-04T00:00:00Z",
            ),
        )
        db.execute(
            "INSERT INTO provider_credentials(provider, api_key, base_url, updated_at) VALUES(?,?,?,?)",
            ("gemini", "secret-key", None, "2026-12-04T00:00:00Z"),
        )

    assert db.execute("SELECT title FROM clips WHERE campaign_id='camp-1'").fetchone()[0] == "1v5 Clutch"
    db.close()


def test_toolchain_prefers_env_override_and_detects_missing_binaries(tmp_path: Path, monkeypatch) -> None:
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffprobe = tmp_path / "ffprobe.exe"
    fake_ffmpeg.write_text("stub", encoding="utf-8")
    fake_ffprobe.write_text("stub", encoding="utf-8")

    monkeypatch.setenv("CLIPFINDER_FFMPEG", str(fake_ffmpeg))
    monkeypatch.setenv("CLIPFINDER_FFPROBE", str(fake_ffprobe))

    assert resolve_ffmpeg() == str(fake_ffmpeg)
    assert resolve_ffprobe() == str(fake_ffprobe)

    status = detect_toolchain(check_filters=False)
    assert status.ffmpeg_path == str(fake_ffmpeg)
    assert status.ffprobe_path == str(fake_ffprobe)
    assert isinstance(status.yt_dlp_available, bool)
    assert isinstance(status.gpu_detected, bool)


def test_ensure_ffmpeg_on_path_prepends_bin_directory(tmp_path: Path, monkeypatch) -> None:
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffmpeg.write_text("stub", encoding="utf-8")
    monkeypatch.setenv("CLIPFINDER_FFMPEG", str(fake_ffmpeg))
    monkeypatch.setenv("PATH", r"C:\Windows\System32")

    resolved = ensure_ffmpeg_on_path()
    assert resolved == str(fake_ffmpeg)
    entries = [p.lower() for p in os.environ["PATH"].split(os.pathsep)]
    assert str(tmp_path.resolve()).lower() in entries
