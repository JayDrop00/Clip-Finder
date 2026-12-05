from __future__ import annotations

from clipfinder.captions.ass_builder import WordTiming, build_ass_subtitles
from clipfinder.framing.detector import FramingPlan
from clipfinder.render.ffmpeg_renderer import build_filtergraph


def test_build_ass_subtitles_enforces_9_16_safe_zones_for_all_presets() -> None:
    words = [
        WordTiming(word="No", start=0.2, end=0.5),
        WordTiming(word="shot", start=0.5, end=0.9),
        WordTiming(word="he", start=0.9, end=1.1),
        WordTiming(word="hit", start=1.1, end=1.5),
        WordTiming(word="that!", start=1.5, end=2.0),
    ]

    for preset in ("hormozi_pop", "submagic_neon", "clean_karaoke", "minimal_box"):
        ass_text = build_ass_subtitles(words, preset=preset, layout="gaming_split_cam", chunk_size=2)
        assert "PlayResX: 1080" in ass_text
        assert "PlayResY: 1920" in ass_text
        assert "Dialogue:" in ass_text
        style_line = next(line for line in ass_text.splitlines() if line.startswith("Style: Default,"))
        parts = style_line.split(",")
        margin_l = int(parts[19])
        margin_r = int(parts[20])
        margin_v = int(parts[21])
        assert margin_l >= 90
        assert margin_r >= 150
        assert margin_v >= 420

    assert build_ass_subtitles(words, preset="off", layout="gaming_split_cam") == ""


def test_build_filtergraph_outputs_1080x1920_for_all_four_layouts() -> None:
    plans = [
        FramingPlan(
            layout="gaming_split_cam",
            cam_box=(10, 10, 300, 220),
            primary_box=(240, 0, 800, 720),
            secondary_box=None,
            summary="Corner cam detected",
        ),
        FramingPlan(
            layout="podcast_dual_stack",
            cam_box=None,
            primary_box=(80, 60, 500, 560),
            secondary_box=(700, 60, 500, 560),
            summary="Two speakers detected",
        ),
        FramingPlan(
            layout="cinema_blur",
            cam_box=None,
            primary_box=None,
            secondary_box=None,
            summary="No webcam",
        ),
        FramingPlan(
            layout="full_9_16",
            cam_box=None,
            primary_box=(440, 0, 405, 720),
            secondary_box=None,
            summary="Single speaker",
        ),
    ]
    for plan in plans:
        graph = build_filtergraph(plan, frame_width=1280, frame_height=720, ass_path=None)
        assert "1080" in graph
        assert "1920" in graph or "vstack" in graph or "overlay" in graph
