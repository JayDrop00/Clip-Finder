from __future__ import annotations

from pathlib import Path

import pytest

from clipfinder.framing.detector import (
    classify_face_clusters,
    detect_framing,
    ensure_yunet_model,
)
from clipfinder.ingest.media_ingest import (
    LiveStreamNotSupportedError,
    _ytdlp_base_opts,  # pyright: ignore[reportPrivateUsage]
    estimate_temp_disk_bytes,
    parse_probe_json,
    parse_silencedetect_stderr,
    parse_vtt_file,
)


def test_parse_probe_json_rejects_live_stream() -> None:
    with pytest.raises(LiveStreamNotSupportedError):
        parse_probe_json(
            "https://www.twitch.tv/some_streamer",
            {"title": "Live Ranked", "is_live": True, "duration": None},
        )


def test_parse_probe_json_estimates_low_audio_first_disk_footprint() -> None:
    meta = parse_probe_json(
        "https://www.twitch.tv/videos/2398471920",
        {
            "title": "4 Hour Ranked Grind",
            "is_live": False,
            "duration": 14400.0,
            "subtitles": {},
            "automatic_captions": {},
            "heatmap": [{"start_time": 1200.0, "end_time": 1220.0, "value": 0.95}],
        },
    )
    assert meta.platform == "twitch"
    assert meta.duration == 14400.0
    # 4 hours audio (~180 MB) + ~8 clip slices (~200-350 MB) must be vastly below a 10 GB full VOD
    assert 150_000_000 <= meta.estimated_temp_bytes <= 700_000_000
    assert meta.heatmap_peaks == [1210.0]


def test_estimate_temp_disk_bytes_uses_even_less_when_captions_available() -> None:
    with_caps = estimate_temp_disk_bytes(duration_seconds=7200.0, has_captions=True, max_clips=6)
    without_caps = estimate_temp_disk_bytes(duration_seconds=7200.0, has_captions=False, max_clips=6)
    assert with_caps < without_caps


def test_parse_silencedetect_stderr_extracts_muted_dmca_spans() -> None:
    sample_log = """
[silencedetect @ 000001] silence_start: 120.5
[silencedetect @ 000001] silence_end: 185.2 | silence_duration: 64.7
[silencedetect @ 000001] silence_start: 400.0
[silencedetect @ 000001] silence_end: 401.2 | silence_duration: 1.2
"""
    spans = parse_silencedetect_stderr(sample_log, min_muted_seconds=10.0)
    assert spans == [(120.5, 185.2)]


def test_classify_face_clusters_detects_all_four_viral_layouts() -> None:
    # 1. Persistent small corner webcam across 8 of 10 sampled frames -> gaming_split_cam
    corner_frames = [[(20, 20, 140, 110)] for _ in range(8)] + [[], []]
    gaming = classify_face_clusters(corner_frames, frame_width=1280, frame_height=720)
    assert gaming.layout == "gaming_split_cam"
    assert gaming.cam_box is not None

    # 2. Persistent left and right speakers -> podcast_dual_stack
    dual_frames = [[(160, 140, 200, 220), (880, 140, 200, 220)] for _ in range(9)] + [[]]
    podcast = classify_face_clusters(dual_frames, frame_width=1280, frame_height=720)
    assert podcast.layout == "podcast_dual_stack"
    assert podcast.primary_box is not None and podcast.secondary_box is not None

    # 3. Single large centered face -> full_9_16
    solo_frames = [[(470, 120, 320, 340)] for _ in range(9)] + [[]]
    solo = classify_face_clusters(solo_frames, frame_width=1280, frame_height=720)
    assert solo.layout == "full_9_16"

    # 4. Zero persistent faces -> cinema_blur
    nocam_frames: list[list[tuple[int, int, int, int]]] = [[] for _ in range(10)]
    nocam = classify_face_clusters(nocam_frames, frame_width=1280, frame_height=720)
    assert nocam.layout == "cinema_blur"


def test_ytdlp_sleep_preset_and_rolling_vtt_deduplication(tmp_path: Path) -> None:
    opts = _ytdlp_base_opts(None)
    assert opts["sleep_interval_requests"] >= 1.0
    assert opts["sleep_interval"] >= 2.0
    assert opts["sleep_interval_subtitles"] >= 2.0

    vtt = tmp_path / "rollup.vtt"
    vtt.write_text(
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:03.000\n"
        "Oh my hair is in my face.\n"
        "Bro why is it every single time\n\n"
        "00:00:03.000 --> 00:00:05.500\n"
        "Bro why is it every single time\n"
        "I launch up on this computer\n",
        encoding="utf-8",
    )
    segs = parse_vtt_file(vtt)
    combined = " ".join(s.text for s in segs)
    assert combined.count("Bro why is it every single time") == 1


def test_detect_framing_handles_opencv_5_without_cascade_classifier(tmp_path: Path) -> None:
    import cv2  # type: ignore[import-untyped]
    import numpy as np

    video_path = tmp_path / "synthetic_clip.avi"
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")  # type: ignore[attr-defined]
    writer = cv2.VideoWriter(str(video_path), fourcc, 10.0, (640, 360))
    try:
        for _ in range(10):
            frame = np.zeros((360, 640, 3), dtype=np.uint8)
            writer.write(frame)
    finally:
        writer.release()

    model_file = ensure_yunet_model()
    assert model_file is not None and model_file.exists()
    plan = detect_framing(video_path, sample_count=5)
    assert plan.layout == "cinema_blur"
    assert "No persistent webcam detected" in plan.summary

