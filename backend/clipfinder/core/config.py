from __future__ import annotations

import os
from pathlib import Path


def app_data_dir() -> Path:
    default_root = Path.home() / "AppData" / "Local"
    root = Path(os.environ.get("LOCALAPPDATA", str(default_root)))
    path = root / "ClipFinder"
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    configured = os.environ.get("CLIPFINDER_DB")
    path = Path(configured) if configured else app_data_dir() / "database" / "clipfinder.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def workspace_path() -> Path:
    configured = os.environ.get("CLIPFINDER_WORKSPACE")
    path = Path(configured) if configured else app_data_dir() / "workspace"
    for child in ("jobs", "index", "exports"):
        (path / child).mkdir(parents=True, exist_ok=True)
    return path
