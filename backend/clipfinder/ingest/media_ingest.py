from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, cast

from clipfinder.captions.ass_builder import WordTiming
from clipfinder.core.config import app_data_dir
from clipfinder.media.toolchain import ensure_ffmpeg_on_path, resolve_ffmpeg
from clipfinder.providers.moment_ranker import TranscriptSegment


class LiveStreamNotSupportedError(ValueError):
    """Raised when the user pastes an active live stream instead of a completed VOD."""


@dataclass(frozen=True)
class StreamMetadata:
    url: str
    platform: str
    title: str
    duration: float
    is_live: bool
    has_subtitles: bool
    estimated_temp_bytes: int
    heatmap_peaks: list[float]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AudioDynamics:
    loud_peaks: list[float]
    muted_spans: list[tuple[float, float]]


@dataclass(frozen=True)
class IngestedSource:
    segments: list[TranscriptSegment]
    dynamics: AudioDynamics
    temp_audio_path: Path | None


def detect_platform(url: str) -> str:
    lowered = url.lower()
    if "twitch.tv" in lowered:
        return "twitch"
    if "youtube.com" in lowered or "youtu.be" in lowered:
        return "youtube"
    return "web"


def estimate_temp_disk_bytes(
    *, duration_seconds: float, has_captions: bool, max_clips: int = 8
) -> int:
    audio_bytes = 2_000_000 if has_captions else int(max(60.0, duration_seconds) * 12_500)
    slice_bytes = max_clips * 32_000_000
    return audio_bytes + slice_bytes


def parse_probe_json(url: str, data: dict[str, Any], *, max_clips: int = 8) -> StreamMetadata:
    is_live = bool(data.get("is_live")) or str(data.get("live_status", "")) == "is_live"
    if is_live:
        raise LiveStreamNotSupportedError(
            "Active live streams cannot be clipped in audio-first mode. "
            "Wait until the VOD is published or paste a completed VOD URL."
        )
    duration = float(data.get("duration") or 0.0)
    subtitles: dict[str, Any] = cast(dict[str, Any], data.get("subtitles") or {})
    auto_caps: dict[str, Any] = cast(dict[str, Any], data.get("automatic_captions") or {})
    has_subs = any(
        str(lang).startswith("en") for lang in (*subtitles.keys(), *auto_caps.keys())
    ) or bool(subtitles)

    heatmap_peaks: list[float] = []
    raw_heatmap: list[Any] = cast(list[Any], data.get("heatmap") or [])
    for entry in raw_heatmap:
        if not isinstance(entry, dict):
            continue
        item = cast(dict[str, Any], entry)
        try:
            if float(item.get("value", 0.0)) >= 0.7:
                mid = (float(item["start_time"]) + float(item["end_time"])) / 2.0
                heatmap_peaks.append(round(mid, 1))
        except (KeyError, TypeError, ValueError):
            continue

    return StreamMetadata(
        url=url,
        platform=detect_platform(url),
        title=str(data.get("title") or "Untitled Stream").strip()[:140],
        duration=duration,
        is_live=False,
        has_subtitles=has_subs,
        estimated_temp_bytes=estimate_temp_disk_bytes(
            duration_seconds=duration, has_captions=has_subs, max_clips=max_clips
        ),
        heatmap_peaks=heatmap_peaks,
    )


def _ytdlp_base_opts(cookies_browser: str | None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        # Equivalent to yt-dlp `-t sleep` preset to prevent YouTube guest session rate-limits
        "sleep_interval_requests": 1.0,
        "sleep_interval": 2.0,
        "max_sleep_interval": 5.0,
        "sleep_interval_subtitles": 2.0,
    }
    ffmpeg = ensure_ffmpeg_on_path()
    if ffmpeg:
        opts["ffmpeg_location"] = str(Path(ffmpeg).parent)
    cookie_txt = app_data_dir() / "cookies.txt"
    if cookie_txt.exists():
        opts["cookiefile"] = str(cookie_txt)
    elif cookies_browser and cookies_browser != "none":
        opts["cookiesfrombrowser"] = (cookies_browser,)
    return opts


def _run_ydl_extract(url: str, opts: dict[str, Any]) -> dict[str, Any]:
    import yt_dlp  # type: ignore[import-untyped]

    try:
        with yt_dlp.YoutubeDL(cast(Any, opts)) as ydl:
            info: Any = ydl.extract_info(url, download=False)
            sanitized: Any = ydl.sanitize_info(info)
    except Exception as exc:
        # On Windows, open Chrome/Edge locks its SQLite cookie DB; fall back without browser cookies
        if "cookiesfrombrowser" in opts and ("cookie" in str(exc).lower() or "permission" in str(exc).lower()):
            fallback = {k: v for k, v in opts.items() if k != "cookiesfrombrowser"}
            with yt_dlp.YoutubeDL(cast(Any, fallback)) as ydl:
                info = ydl.extract_info(url, download=False)
                sanitized = ydl.sanitize_info(info)
        else:
            raise
    if not isinstance(sanitized, dict):
        raise TypeError("Unable to read stream metadata from URL")
    return cast(dict[str, Any], sanitized)


def probe_url(
    url: str,
    *,
    cookies_browser: str | None = None,
    max_clips: int = 8,
    info_json_out: Path | None = None,
) -> StreamMetadata:
    opts = {**_ytdlp_base_opts(cookies_browser), "skip_download": True}
    sanitized = _run_ydl_extract(url, opts)
    if info_json_out is not None:
        info_json_out.parent.mkdir(parents=True, exist_ok=True)
        info_json_out.write_text(json.dumps(sanitized), encoding="utf-8")
    return parse_probe_json(url, sanitized, max_clips=max_clips)


def parse_silencedetect_stderr(
    stderr_text: str, *, min_muted_seconds: float = 10.0
) -> list[tuple[float, float]]:
    spans: list[tuple[float, float]] = []
    current_start: float | None = None
    for line in stderr_text.splitlines():
        start_match = re.search(r"silence_start:\s*([0-9.]+)", line)
        if start_match:
            current_start = float(start_match.group(1))
            continue
        end_match = re.search(
            r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", line
        )
        if end_match and current_start is not None:
            end_t = float(end_match.group(1))
            dur = float(end_match.group(2))
            if dur >= min_muted_seconds:
                spans.append((round(current_start, 2), round(end_t, 2)))
            current_start = None
    return spans


def analyze_audio_dynamics(audio_path: Path) -> AudioDynamics:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg or not audio_path.exists():
        return AudioDynamics(loud_peaks=[], muted_spans=[])

    silence_proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(audio_path),
            "-af",
            "silencedetect=noise=-45dB:d=10",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    muted_spans = parse_silencedetect_stderr(silence_proc.stderr, min_muted_seconds=10.0)

    peak_proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(audio_path),
            "-af",
            "astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    peaks: list[float] = []
    last_pts = 0.0
    for line in peak_proc.stdout.splitlines():
        pts_m = re.search(r"pts_time:([0-9.]+)", line)
        if pts_m:
            last_pts = float(pts_m.group(1))
        rms_m = re.search(r"RMS_level=(-?[0-9.]+)", line)
        if rms_m:
            rms = float(rms_m.group(1))
            if rms > -14.0 and (not peaks or last_pts - peaks[-1] >= 8.0):
                peaks.append(round(last_pts, 1))
    return AudioDynamics(loud_peaks=peaks, muted_spans=muted_spans)


def parse_vtt_file(vtt_path: Path) -> list[TranscriptSegment]:
    text = vtt_path.read_text(encoding="utf-8", errors="ignore")
    segments: list[TranscriptSegment] = []
    time_re = re.compile(
        r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})"
    )

    def _to_sec(h: str | None, m: str, s: str, ms: str) -> float:
        return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0

    lines = text.splitlines()
    prev_lines: set[str] = set()
    idx = 0
    while idx < len(lines):
        match = time_re.search(lines[idx])
        if not match:
            idx += 1
            continue
        start = _to_sec(match.group(1), match.group(2), match.group(3), match.group(4))
        end = _to_sec(match.group(5), match.group(6), match.group(7), match.group(8))
        idx += 1
        raw_cue_lines: list[str] = []
        while idx < len(lines) and lines[idx].strip():
            cleaned = re.sub(r"<[^>]+>", "", lines[idx]).strip()
            if cleaned:
                raw_cue_lines.append(cleaned)
            idx += 1
        # Deduplicate YouTube 2-line rollup repeats where line 1 echoes previous cue
        novel_lines = [ln for ln in raw_cue_lines if ln not in prev_lines]
        if raw_cue_lines:
            prev_lines = set(raw_cue_lines)
        joined = " ".join(novel_lines).strip()
        if joined and end - start >= 0.05 and (not segments or segments[-1].text != joined):
            segments.append(TranscriptSegment(start=round(start, 2), end=round(end, 2), text=joined))
    return segments


def transcribe_audio_cpu(audio_path: Path, *, model_size: str = "base") -> list[TranscriptSegment]:
    from faster_whisper import WhisperModel  # type: ignore[import-untyped]

    model: Any = WhisperModel(model_size, device="cpu", compute_type="int8")
    raw_segments, _info = model.transcribe(str(audio_path), beam_size=1, vad_filter=True)
    return [
        TranscriptSegment(
            start=round(float(seg.start), 2),
            end=round(float(seg.end), 2),
            text=str(seg.text).strip(),
        )
        for seg in raw_segments
        if str(seg.text).strip()
    ]


def transcribe_clip_words(media_path: Path, *, model_size: str = "base") -> list[WordTiming]:
    from faster_whisper import WhisperModel  # type: ignore[import-untyped]

    model: Any = WhisperModel(model_size, device="cpu", compute_type="int8")
    raw_segments, _info = model.transcribe(
        str(media_path), beam_size=1, word_timestamps=True, vad_filter=True
    )
    words: list[WordTiming] = []
    for seg in raw_segments:
        raw_words: list[Any] = list(getattr(seg, "words", None) or [])
        for w in raw_words:
            token = str(w.word).strip()
            if token:
                words.append(
                    WordTiming(
                        word=token,
                        start=round(float(w.start), 3),
                        end=round(float(w.end), 3),
                    )
                )
    return words


def _download_target(ydl: Any, url: str, info_json_path: Path | None) -> None:
    if info_json_path is not None and info_json_path.exists():
        ydl.download_with_info_file(str(info_json_path))
    else:
        ydl.download([url])


def fetch_captions_or_audio(
    url: str,
    work_dir: Path,
    *,
    cookies_browser: str | None = None,
    has_subtitles: bool = False,
    whisper_model: str = "base",
    info_json_path: Path | None = None,
) -> IngestedSource:
    import yt_dlp  # type: ignore[import-untyped]

    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Try instant zero-CPU captions when available (reuses cached info.json to avoid re-hitting YouTube)
    if has_subtitles:
        sub_opts: Any = {
            **_ytdlp_base_opts(cookies_browser),
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["en"],
            "subtitlesformat": "vtt",
            "outtmpl": str(work_dir / "subs.%(ext)s"),
        }
        try:
            with yt_dlp.YoutubeDL(sub_opts) as ydl:
                _download_target(ydl, url, info_json_path)
            vtt_files = list(work_dir.glob("subs*.vtt"))
            if vtt_files:
                segs = parse_vtt_file(vtt_files[0])
                if segs:
                    return IngestedSource(
                        segments=segs,
                        dynamics=AudioDynamics(loud_peaks=[], muted_spans=[]),
                        temp_audio_path=None,
                    )
        except Exception:  # noqa: BLE001, S110 - any yt-dlp failure (e.g. HTTP 429) falls back to audio
            # Fall back cleanly to compressed audio transcription
            pass

    # 2. Fall back to lightweight compressed audio-only (~45 MB/hr) + CPU INT8 Whisper
    audio_out = work_dir / "temp_audio.%(ext)s"
    audio_opts: Any = {
        **_ytdlp_base_opts(cookies_browser),
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": str(audio_out),
    }
    with yt_dlp.YoutubeDL(audio_opts) as ydl:
        _download_target(ydl, url, info_json_path)

    candidates = [p for p in work_dir.glob("temp_audio.*") if p.is_file()]
    if not candidates:
        raise RuntimeError("yt-dlp did not produce an audio file for transcription.")
    audio_path = candidates[0]
    dynamics = analyze_audio_dynamics(audio_path)
    segments = transcribe_audio_cpu(audio_path, model_size=whisper_model)
    return IngestedSource(segments=segments, dynamics=dynamics, temp_audio_path=audio_path)


def download_clip_slice(
    url: str,
    *,
    start: float,
    end: float,
    out_path: Path,
    cookies_browser: str | None = None,
    buffer_seconds: float = 2.0,
    info_json_path: Path | None = None,
) -> Path:
    import yt_dlp  # type: ignore[import-untyped]
    from yt_dlp.utils import download_range_func  # type: ignore[import-untyped]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    slice_start = max(0.0, start - buffer_seconds)
    slice_end = max(slice_start + 5.0, end + buffer_seconds)

    opts: Any = {
        **_ytdlp_base_opts(cookies_browser),
        "format": (
            "bestvideo[height<=1080][protocol!=http_dash_segments_generator][ext=mp4]+"
            "bestaudio[protocol!=http_dash_segments_generator][ext=m4a]/"
            "bestvideo[height<=1080][protocol!=http_dash_segments_generator]+"
            "bestaudio[protocol!=http_dash_segments_generator]/"
            "best[height<=1080][protocol!=http_dash_segments_generator]/best"
        ),
        "merge_output_format": "mp4",
        "download_ranges": download_range_func([], [(int(slice_start), int(slice_end))]),
        "force_keyframes_at_cuts": True,
        "outtmpl": str(out_path.with_suffix(".%(ext)s")),
        "overwrites": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        _download_target(ydl, url, info_json_path)

    if out_path.exists():
        return out_path
    produced = list(out_path.parent.glob(f"{out_path.stem}.*"))
    if not produced:
        raise RuntimeError(f"Failed to download clip slice {start:.1f}-{end:.1f}s")
    return produced[0]
