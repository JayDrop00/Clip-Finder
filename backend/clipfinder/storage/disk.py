from __future__ import annotations

import shutil
from pathlib import Path


DEFAULT_MIN_FREE_BYTES = 512 * 1024 * 1024


def free_bytes(path: Path) -> int:
    path.mkdir(parents=True, exist_ok=True)
    return int(shutil.disk_usage(path).free)


def has_space(path: Path, required_bytes: int = DEFAULT_MIN_FREE_BYTES) -> bool:
    return free_bytes(path) >= required_bytes
