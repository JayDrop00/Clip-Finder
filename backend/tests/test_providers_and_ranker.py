from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from clipfinder.db.database import connect
from clipfinder.providers.moment_ranker import (
    TranscriptSegment,
    chunk_transcript,
    rank_moments,
)
from clipfinder.providers.registry import ProviderRegistry


def test_provider_registry_saves_masks_and_lists_models(tmp_path: Path) -> None:
    db = connect(tmp_path / "providers.sqlite")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/api/tags"):
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5:3b"}, {"name": "llama3.1:8b"}]},
            )
        if "generativelanguage.googleapis.com" in url and "/models" in url:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash-preview-tts",
                            "displayName": "Gemini 2.5 Flash Preview TTS",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/gemini-2.5-flash",
                            "displayName": "Gemini 2.5 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/embedding-001",
                            "displayName": "Embedding",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        if "api.anthropic.com" in url and url.endswith("/v1/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "claude-sonnet-4-20250514", "display_name": "Claude Sonnet 4"}]},
            )
        if "api.openai.com" in url and url.endswith("/v1/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "gpt-4.1-mini"}, {"id": "text-embedding-3-small"}]},
            )
        return httpx.Response(404, json={"error": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    registry = ProviderRegistry(db, http_client=client)

    registry.save_credential("gemini", api_key="AIzaTestKey1234567890")
    registry.save_credential("claude", api_key="sk-ant-test-987654321")
    registry.save_credential("openai", api_key="sk-openai-test-555555")

    statuses = {item["provider"]: item for item in registry.masked_status()}
    assert statuses["gemini"]["configured"] is True
    assert "AIzaTestKey1234567890" not in statuses["gemini"]["masked_key"]
    assert statuses["gemini"]["masked_key"].endswith("7890")

    ollama_models = registry.list_models("ollama")
    assert [m.id for m in ollama_models] == ["qwen2.5:3b", "llama3.1:8b"]
    assert ollama_models[0].cpu_friendly is True
    assert ollama_models[1].cpu_friendly is False

    gemini_models = registry.list_models("gemini")
    assert [m.id for m in gemini_models] == ["gemini-2.5-flash"]

    claude_models = registry.list_models("claude")
    assert [m.id for m in claude_models] == ["claude-sonnet-4-20250514"]

    openai_models = registry.list_models("openai")
    assert [m.id for m in openai_models] == ["gpt-4.1-mini"]
    db.close()


def test_chunk_transcript_handles_four_hour_vod_and_excludes_muted_spans() -> None:
    segments = [
        TranscriptSegment(start=float(i * 30), end=float((i + 1) * 30), text=f"Line {i} crazy play")
        for i in range(480)  # 4 hours = 14400 seconds
    ]
    muted_spans = [(600.0, 900.0)]  # 5-minute Twitch DMCA muted block
    peak_times = [125.0, 720.0, 14100.0]

    windows = chunk_transcript(
        segments,
        peak_times=peak_times,
        muted_spans=muted_spans,
        window_seconds=600.0,
        overlap_seconds=60.0,
    )
    assert len(windows) >= 24
    assert windows[-1].end >= 14300.0
    for window in windows:
        for seg in window.segments:
            assert not (seg.start >= 600.0 and seg.end <= 900.0)


def test_select_top_windows_stop_and_compact_lines() -> None:
    from clipfinder.providers.moment_ranker import (
        _merge_compact_lines,  # pyright: ignore[reportPrivateUsage]
        select_top_windows,
    )

    boring = [TranscriptSegment(start=float(i), end=float(i + 1), text="hmm okay") for i in range(5)]
    hype = [TranscriptSegment(start=100.0, end=101.0, text="NO WAY!! insane clutch lol")]
    windows = [
        chunk_transcript(boring, window_seconds=600.0)[0],
        chunk_transcript(hype, peak_times=[100.5], window_seconds=600.0)[0],
    ]
    top = select_top_windows(windows, "funny clutch", max_windows=1)
    assert len(top) == 1
    assert "insane" in top[0].segments[0].text

    long_segs = [TranscriptSegment(start=float(i), end=float(i + 1), text="word") for i in range(60)]
    lines = _merge_compact_lines(long_segs, max_chars=10_000)
    assert 0 < len(lines) < 60

    calls: list[int] = []
    result = rank_moments(
        lambda _s, _u: calls.append(1) or "{}",
        prompt="x",
        windows=windows,
        should_stop=lambda: True,
    )
    assert result == []
    assert calls == []


def test_rank_moments_deduplicates_and_filters_muted_candidates() -> None:
    segments = [
        TranscriptSegment(start=100.0, end=145.0, text="No shot he just hit that 1v5 clutch!"),
        TranscriptSegment(start=650.0, end=700.0, text="Muted song segment"),
    ]
    windows = chunk_transcript(segments, peak_times=[120.0], muted_spans=[(640.0, 720.0)])

    def fake_llm(_system: str, _user: str) -> str:
        payload: dict[str, Any] = {
            "moments": [
                {
                    "title": "1v5 Clutch Insanity",
                    "start": 100.0,
                    "end": 144.0,
                    "hook_score": 96,
                    "reason": "Immediate verbal hook plus scream peak",
                },
                {
                    "title": "Duplicate Overlapping Clutch",
                    "start": 102.0,
                    "end": 145.0,
                    "hook_score": 88,
                    "reason": "Overlap",
                },
                {
                    "title": "Muted DMCA Clip",
                    "start": 650.0,
                    "end": 695.0,
                    "hook_score": 99,
                    "reason": "Should be filtered out because muted",
                },
            ]
        }
        return json.dumps(payload)

    ranked = rank_moments(
        fake_llm,
        prompt="unbelievable moments",
        windows=windows,
        duration_preset="standard_30_60",
        muted_spans=[(640.0, 720.0)],
        max_clips=5,
    )
    assert len(ranked) == 1
    assert ranked[0].title == "1v5 Clutch Insanity"
    assert ranked[0].hook_score == 96.0
