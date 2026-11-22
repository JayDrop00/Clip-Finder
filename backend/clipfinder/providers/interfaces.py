from __future__ import annotations

from pathlib import Path
from typing import Protocol


class TextProvider(Protocol):
    """Local or future opt-in provider for prompt interpretation and ranking."""

    @property
    def name(self) -> str: ...

    def generate(self, prompt: str, *, system_prompt: str | None = None) -> str: ...


class VisionProvider(Protocol):
    """Local or future opt-in provider for describing frames and verification."""

    @property
    def name(self) -> str: ...

    def describe(self, image_path: Path, *, prompt: str) -> str: ...
