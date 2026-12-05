from __future__ import annotations

import subprocess
from pathlib import Path

from clipfinder.framing.detector import FramingPlan
from clipfinder.media.toolchain import resolve_ffmpeg, resolve_ffprobe


def _escape_ffmpeg_sub_path(path: Path) -> str:
    # FFmpeg subtitles/ass filter on Windows needs forward slashes and escaped drive colon
    posix = path.resolve().as_posix()
    return posix.replace(":", r"\:").replace("'", r"\'")


def probe_video_dimensions(video_path: Path) -> tuple[int, int]:
    ffprobe = resolve_ffprobe()
    if not ffprobe or not video_path.exists():
        return (1280, 720)
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode == 0 and "x" in proc.stdout:
        parts = proc.stdout.strip().splitlines()[0].split("x")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return (int(parts[0]), int(parts[1]))
    return (1280, 720)


def build_filtergraph(
    plan: FramingPlan,
    *,
    frame_width: int,
    frame_height: int,
    ass_path: Path | None,
) -> str:
    w, h = max(320, frame_width), max(240, frame_height)

    if plan.layout == "gaming_split_cam":
        cx, cy, cw, ch = plan.cam_box or (0, 0, int(w * 0.25), int(h * 0.30))
        gx, gy, gw, gh = plan.primary_box or (int(w * 0.16), 0, int(w * 0.68), h)
        base = (
            f"[0:v]split=2[vcam][vgame];"
            f"[vcam]crop={cw}:{ch}:{cx}:{cy},scale=1080:692:force_original_aspect_ratio=increase,"
            f"crop=1080:692,setsar=1[top];"
            f"[vgame]crop={gw}:{gh}:{gx}:{gy},scale=1080:1228:force_original_aspect_ratio=increase,"
            f"crop=1080:1228,setsar=1[bot];"
            f"[top][bot]vstack=inputs=2[vbase]"
        )
    elif plan.layout == "podcast_dual_stack":
        lx, ly, lw, lh = plan.primary_box or (0, 0, w // 2, h)
        rx, ry, rw, rh = plan.secondary_box or (w // 2, 0, w // 2, h)
        base = (
            f"[0:v]split=2[vl][vr];"
            f"[vl]crop={lw}:{lh}:{lx}:{ly},scale=1080:960:force_original_aspect_ratio=increase,"
            f"crop=1080:960,setsar=1[top];"
            f"[vr]crop={rw}:{rh}:{rx}:{ry},scale=1080:960:force_original_aspect_ratio=increase,"
            f"crop=1080:960,setsar=1[bot];"
            f"[top][bot]vstack=inputs=2[vbase]"
        )
    elif plan.layout == "full_9_16":
        px, py, pw, ph = plan.primary_box or (
            max(0, (w - int(h * 9 / 16)) // 2),
            0,
            min(w, int(h * 9 / 16)),
            h,
        )
        base = (
            f"[0:v]crop={pw}:{ph}:{px}:{py},scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,setsar=1[vbase]"
        )
    else:
        # Cinema Blur (No Cam): preserves full 16:9 HUD over blurred ambient 9:16 canvas
        base = (
            "[0:v]split=2[vbg][vfg];"
            "[vbg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
            "boxblur=24:6,eq=brightness=-0.16,setsar=1[bg];"
            "[vfg]scale=1080:-2:force_original_aspect_ratio=decrease,setsar=1[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2[vbase]"
        )

    if ass_path is not None:
        escaped = _escape_ffmpeg_sub_path(ass_path)
        return f"{base};[vbase]ass='{escaped}'[vout]"
    return f"{base};[vbase]null[vout]"


def render_vertical_clip(
    *,
    source_path: Path,
    out_path: Path,
    framing: FramingPlan,
    ass_path: Path | None = None,
    trim_start: float = 0.0,
    trim_duration: float | None = None,
    normalize_audio: bool = True,
) -> Path:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "FFmpeg is not installed. Click 'Install Portable FFmpeg' in Models & Disk or run npm run setup:ffmpeg."
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame_w, frame_h = probe_video_dimensions(source_path)
    filtergraph = build_filtergraph(
        framing, frame_width=frame_w, frame_height=frame_h, ass_path=ass_path
    )

    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if trim_start > 0:
        cmd.extend(["-ss", f"{trim_start:.2f}"])
    cmd.extend(["-i", str(source_path)])
    if trim_duration is not None and trim_duration > 1.0:
        cmd.extend(["-t", f"{trim_duration:.2f}"])

    cmd.extend(
        [
            "-filter_complex",
            filtergraph,
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
        ]
    )
    if normalize_audio:
        cmd.extend(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"])
    cmd.append(str(out_path))

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg render failed: {proc.stderr.strip() or 'unknown error'}")
    return out_path
