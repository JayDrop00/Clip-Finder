from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

DURATION_BOUNDS: dict[str, tuple[float, float]] = {
    "punchy_15_35": (15.0, 35.0),
    "standard_30_60": (25.0, 60.0),
    "monetized_60_90": (55.0, 90.0),
}


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptWindow:
    start: float
    end: float
    segments: list[TranscriptSegment]
    peak_times: list[float]


@dataclass(frozen=True)
class MomentCandidate:
    title: str
    start: float
    end: float
    hook_score: float
    reason: str
    transcript_text: str


def _overlaps_any(start: float, end: float, spans: list[tuple[float, float]]) -> bool:
    for s_start, s_end in spans:
        overlap = min(end, s_end) - max(start, s_start)
        if overlap > 0:
            # Reject if >= 25% of the segment or > 3s is muted
            duration = max(0.1, end - start)
            if overlap / duration >= 0.25 or overlap >= 3.0:
                return True
    return False


def chunk_transcript(
    segments: list[TranscriptSegment],
    *,
    peak_times: list[float] | None = None,
    muted_spans: list[tuple[float, float]] | None = None,
    window_seconds: float = 600.0,
    overlap_seconds: float = 60.0,
) -> list[TranscriptWindow]:
    muted = muted_spans or []
    peaks = peak_times or []
    filtered = [seg for seg in segments if not _overlaps_any(seg.start, seg.end, muted)]
    if not filtered:
        return []

    min_t = filtered[0].start
    max_t = max(seg.end for seg in filtered)
    step = max(60.0, window_seconds - overlap_seconds)

    windows: list[TranscriptWindow] = []
    cursor = min_t
    while cursor <= max_t:
        win_end = cursor + window_seconds
        win_segs = [seg for seg in filtered if seg.end > cursor and seg.start < win_end]
        if win_segs:
            win_peaks = [p for p in peaks if cursor <= p <= win_end]
            windows.append(
                TranscriptWindow(
                    start=cursor,
                    end=min(win_end, max_t),
                    segments=win_segs,
                    peak_times=win_peaks,
                )
            )
        if win_end >= max_t:
            break
        cursor += step
    return windows


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    try:
        parsed: Any = json.loads(text)
        if isinstance(parsed, dict):
            return cast(dict[str, Any], parsed)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return cast(dict[str, Any], parsed)
        except json.JSONDecodeError:
            pass
    return {"moments": []}


def _collect_transcript_excerpt(
    windows: list[TranscriptWindow], start: float, end: float
) -> str:
    seen: set[tuple[float, str]] = set()
    pieces: list[str] = []
    for win in windows:
        for seg in win.segments:
            if seg.end >= start and seg.start <= end:
                key = (seg.start, seg.text)
                if key not in seen:
                    seen.add(key)
                    pieces.append(seg.text.strip())
    return " ".join(pieces).strip()


def _merge_compact_lines(segments: list[TranscriptSegment], max_chars: int) -> list[str]:
    lines: list[str] = []
    total = 0
    group_start: float | None = None
    group_end = 0.0
    group_text: list[str] = []

    def flush() -> bool:
        nonlocal total, group_start, group_text
        if group_start is None or not group_text:
            return True
        line = f"[{group_start:.1f}-{group_end:.1f}] {' '.join(group_text)}"
        if total + len(line) > max_chars:
            return False
        lines.append(line)
        total += len(line) + 1
        group_start = None
        group_text = []
        return True

    for seg in segments:
        if group_start is None:
            group_start = seg.start
        group_end = seg.end
        group_text.append(seg.text.strip())
        if group_end - group_start >= 12.0 and not flush():
            return lines
    flush()
    return lines


_HYPE_WORDS = (
    "haha", "lol", "clutch", "insane", "crazy", "no way", "wtf", "bro",
    "unbelievable", "clip", "wait",
)


def select_top_windows(
    windows: list[TranscriptWindow], prompt: str, max_windows: int
) -> list[TranscriptWindow]:
    if len(windows) <= max_windows:
        return list(windows)
    keywords = [w for w in re.findall(r"[a-z']{4,}", prompt.lower())]

    def score(window: TranscriptWindow) -> float:
        text = " ".join(seg.text for seg in window.segments).lower()
        total = len(window.peak_times) * 15.0
        total += text.count("!") + text.count("?")
        total += sum(text.count(word) * 3 for word in _HYPE_WORDS)
        total += sum(text.count(word) * 2 for word in keywords)
        return total

    ranked = sorted(windows, key=score, reverse=True)[:max_windows]
    return sorted(ranked, key=lambda w: w.start)


def rank_moments(
    generate_fn: Callable[[str, str], str],
    *,
    prompt: str,
    windows: list[TranscriptWindow],
    duration_preset: str = "standard_30_60",
    muted_spans: list[tuple[float, float]] | None = None,
    max_clips: int = 8,
    max_windows: int = 8,
    max_window_chars: int = 12000,
    should_stop: Callable[[], bool] | None = None,
    on_window_done: Callable[[int, int], None] | None = None,
) -> list[MomentCandidate]:
    min_dur, max_dur = DURATION_BOUNDS.get(duration_preset, (25.0, 60.0))
    muted = muted_spans or []

    system_prompt = (
        "You are an expert viral TikTok / YouTube Shorts / Reels Content Rewards clip producer. "
        "Given timestamped transcript lines and audio excitement peaks, find the strongest "
        "clips matching the user's request. Start each clip on an immediate 0.5-1.5s verbal or "
        "emotional hook. Respond ONLY with valid JSON: "
        '{"moments":[{"title":"short punchy title","start":123.0,"end":165.0,'
        '"hook_score":92,"reason":"why this holds retention"}]}'
    )

    selected = select_top_windows(windows, prompt, max_windows)
    raw_candidates: list[MomentCandidate] = []
    for idx, window in enumerate(selected):
        if should_stop is not None and should_stop():
            return []
        lines = _merge_compact_lines(window.segments, max_window_chars)
        peak_note = (
            ", ".join(f"{p:.1f}s" for p in window.peak_times[:20])
            if window.peak_times
            else "none"
        )
        user_prompt = (
            f"User request: {prompt}\n"
            f"Target clip duration: {min_dur:.0f}-{max_dur:.0f} seconds.\n"
            f"High-energy audio/replay spikes in this window: {peak_note}\n"
            f"Return at most 3 top moments from this window.\n\n"
            + "\n".join(lines)
        )
        raw_text = generate_fn(system_prompt, user_prompt)
        parsed = _extract_json_object(raw_text)
        for item in parsed.get("moments", []):
            try:
                start = float(item["start"])
                end = float(item["end"])
                score = float(item.get("hook_score", 70.0))
            except (KeyError, TypeError, ValueError):
                continue
            if end <= start + 5.0:
                continue
            if end - start > max_dur + 15.0:
                end = start + max_dur
            if _overlaps_any(start, end, muted):
                continue
            raw_candidates.append(
                MomentCandidate(
                    title=str(item.get("title") or "Highlight Moment").strip()[:90],
                    start=round(start, 2),
                    end=round(end, 2),
                    hook_score=max(0.0, min(100.0, score)),
                    reason=str(item.get("reason") or "Matches user prompt").strip()[:220],
                    transcript_text=_collect_transcript_excerpt(windows, start, end),
                )
            )
        if on_window_done is not None:
            on_window_done(idx + 1, len(selected))

    raw_candidates.sort(key=lambda c: c.hook_score, reverse=True)
    deduped: list[MomentCandidate] = []
    for cand in raw_candidates:
        overlaps_existing = any(
            min(cand.end, kept.end) - max(cand.start, kept.start) > 5.0 for kept in deduped
        )
        if not overlaps_existing:
            deduped.append(cand)
        if len(deduped) >= max_clips:
            break
    return deduped
