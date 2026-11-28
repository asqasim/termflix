"""Image viewer and video launcher used by the TUI screens."""

from __future__ import annotations

import sys
from pathlib import Path

from termflix.compat import get_terminal_size
from termflix.formats import is_image, is_video
from termflix.image import RenderMode, convert_image
from termflix.terminal import CLEAR, get_key
from termflix.video import VideoPlayer


def play_file(path: Path) -> None:
    """Route a file to the correct player based on its extension."""
    if is_image(path):
        view_image(path)
    elif is_video(path):
        play_video(path)


def view_image(path: Path, all_images: list[Path] | None = None) -> None:
    """Show an image full-screen with prev/next navigation and mode toggles."""
    images = all_images or [path]
    index = images.index(path) if path in images else 0
    colored = True
    mode = RenderMode.ASCII
    last_size = (0, 0)

    while True:
        current = images[index]
        cols, lines = get_terminal_size()

        # re-render if size changed or new image
        if (cols, lines) != last_size:
            last_size = (cols, lines)
            result = convert_image(current, colored=colored, mode=mode)
            sys.stdout.write(CLEAR)
            sys.stdout.write(result)

            status = (
                f"  {current.name}"
                f"  [{index + 1}/{len(images)}]"
                f"  c color  b braille"
                f"  ←→ navigate  q back"
            )
            sys.stdout.write(f"\033[{lines};0H\033[K\033[90m{status}\033[0m")
            sys.stdout.flush()

        key = get_key()

        if key == "right":
            index = (index + 1) % len(images)
            last_size = (0, 0)  # force re-render
        elif key == "left":
            index = (index - 1) % len(images)
            last_size = (0, 0)
        elif key == "c":
            colored = not colored
            last_size = (0, 0)
        elif key == "b":
            mode = RenderMode.BRAILLE if mode == RenderMode.ASCII else RenderMode.ASCII
            last_size = (0, 0)
        elif key in ("q", "esc"):
            break


def play_video(path: Path) -> None:
    """Play a video in the terminal."""
    player = VideoPlayer(path, colored=True, mode=RenderMode.ASCII)
    player.play()
