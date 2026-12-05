from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from clipfinder.core.config import app_data_dir


@dataclass(frozen=True)
class ToolchainStatus:
    ffmpeg_path: str | None
    ffprobe_path: str | None
    yt_dlp_available: bool
    libass_supported: bool
    faster_whisper_available: bool
    opencv_available: bool
    gpu_detected: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def local_bin_dir() -> Path:
    path = app_data_dir() / "bin"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_binary(env_var: str, exe_name: str) -> str | None:
    configured = os.environ.get(env_var)
    if configured and Path(configured).exists():
        return configured

    local_candidate = local_bin_dir() / exe_name
    if local_candidate.exists():
        return str(local_candidate)

    winget_link = app_data_dir().parent / "Microsoft" / "WinGet" / "Links" / exe_name
    if winget_link.exists():
        return str(winget_link)

    on_path = shutil.which(exe_name) or shutil.which(exe_name.removesuffix(".exe"))
    if on_path:
        return on_path

    return None


def resolve_ffmpeg() -> str | None:
    return _resolve_binary("CLIPFINDER_FFMPEG", "ffmpeg.exe")


def resolve_ffprobe() -> str | None:
    return _resolve_binary("CLIPFINDER_FFPROBE", "ffprobe.exe")


def ensure_ffmpeg_on_path() -> str | None:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        return None
    bin_dir = str(Path(ffmpeg).resolve().parent)
    current = os.environ.get("PATH", "")
    existing = {entry.strip().lower() for entry in current.split(os.pathsep) if entry.strip()}
    if bin_dir.lower() not in existing:
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{current}" if current else bin_dir
        ff_mod = sys.modules.get("yt_dlp.postprocessor.ffmpeg")
        if ff_mod is not None:
            pp_cls: Any = getattr(ff_mod, "FFmpegPostProcessor", None)
            if pp_cls is not None and hasattr(pp_cls, "_version_cache"):
                pp_cls._version_cache = {}
    return ffmpeg


def _check_libass(ffmpeg_path: str | None) -> bool:
    if not ffmpeg_path:
        return False
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        output = f"{proc.stdout}\n{proc.stderr}"
        return " subtitles " in output or " ass " in output
    except OSError:
        return False


def _detect_gpu() -> bool:
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return False
    try:
        proc = subprocess.run(
            [nvidia_smi, "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except OSError:
        return False


def detect_toolchain(*, check_filters: bool = True) -> ToolchainStatus:
    ffmpeg = ensure_ffmpeg_on_path()
    ffprobe = resolve_ffprobe()
    return ToolchainStatus(
        ffmpeg_path=ffmpeg,
        ffprobe_path=ffprobe,
        yt_dlp_available=importlib.util.find_spec("yt_dlp") is not None
        or shutil.which("yt-dlp") is not None,
        libass_supported=_check_libass(ffmpeg) if check_filters else False,
        faster_whisper_available=importlib.util.find_spec("faster_whisper") is not None,
        opencv_available=importlib.util.find_spec("cv2") is not None,
        gpu_detected=_detect_gpu(),
    )
