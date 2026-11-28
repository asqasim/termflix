"""Supported media formats and helpers to classify files by extension."""

from __future__ import annotations

from pathlib import Path

IMAGE_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp"})
VIDEO_EXTS: frozenset[str] = frozenset({".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv"})
SUPPORTED_EXTS: frozenset[str] = IMAGE_EXTS | VIDEO_EXTS


def is_image(path: str | Path) -> bool:
    """Return True if ``path`` has a supported image extension."""
    return Path(path).suffix.lower() in IMAGE_EXTS


def is_video(path: str | Path) -> bool:
    """Return True if ``path`` has a supported video extension."""
    return Path(path).suffix.lower() in VIDEO_EXTS


def is_supported(path: str | Path) -> bool:
    """Return True if ``path`` is a supported image or video file."""
    return Path(path).suffix.lower() in SUPPORTED_EXTS
