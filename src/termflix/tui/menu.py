from __future__ import annotations

import sys
from pathlib import Path

from termflix.compat import get_terminal_size
from termflix.formats import SUPPORTED_EXTS, is_image, is_video
from termflix.terminal import (
    C_CYAN,
    C_DIM,
    C_GREEN,
    C_GREY,
    C_RED,
    C_RESET,
    C_WHITE,
    C_YELLOW,
    CLEAR,
    HIDE_CUR,
    SHOW_CUR,
    center_col,
    get_key,
    move,
)
from termflix.tui.viewer import play_video, view_image


def _draw_menu(
    title: str,
    items: list[tuple[str, str]],  # (label, colour)
    selected: int,
    footer: str = "↑↓ navigate   enter select   q quit",
) -> None:
    """Draw a centered menu with the selected item highlighted."""
    cols, lines = get_terminal_size()
    buf: list[str] = []

    buf.append(CLEAR)

    # title
    title_row = lines // 2 - len(items) - 3
    buf.append(move(title_row, center_col(title)))
    buf.append(C_GREEN + title + C_RESET)

    # divider
    div = "─" * min(30, cols - 4)
    buf.append(move(title_row + 1, center_col(div)))
    buf.append(C_GREY + div + C_RESET)

    # menu items
    for i, (label, colour) in enumerate(items):
        row = title_row + 3 + i * 2
        col = center_col(f"  {label}  ")

        if i == selected:
            buf.append(move(row, col - 2))
            buf.append("\033[48;2;0;40;20m" + C_GREEN + "  " + label + "  " + C_RESET)
        else:
            buf.append(move(row, col))
            buf.append(colour + C_DIM + label + C_RESET)

    # footer
    buf.append(move(lines - 2, center_col(footer)))
    buf.append(C_GREY + footer + C_RESET)

    sys.stdout.write("".join(buf))
    sys.stdout.flush()


def run_home() -> str | None:
    """Show the home menu. Returns the selected action key or None to quit."""
    items = [
        ("Browse files", C_WHITE),
        ("Paste a path", C_WHITE),
        ("Quit", C_GREY),
    ]
    keys = ["browse", "path", "quit"]
    sel = 0

    sys.stdout.write(HIDE_CUR)

    try:
        while True:
            _draw_menu("termflix", items, sel)
            key = get_key()

            if key == "up":
                sel = (sel - 1) % len(items)
            elif key == "down":
                sel = (sel + 1) % len(items)
            elif key == "enter":
                return keys[sel]
            elif key in ("q", "esc"):
                return "quit"

    finally:
        sys.stdout.write(SHOW_CUR)


def run_browse(start: Path | None = None) -> Path | None:
    """Folder browser. Returns selected file path or None if user goes back."""
    current = start or Path.cwd()

    sys.stdout.write(HIDE_CUR)

    try:
        while True:
            # scan current folder
            entries: list[tuple[str, Path, str]] = []

            if current.parent != current:
                entries.append(("..  go up", current.parent, "up"))

            try:
                all_entries = sorted(current.iterdir())
            except PermissionError:
                all_entries = []

            for e in all_entries:
                if e.is_dir() and not e.name.startswith("."):
                    entries.append((f"▸  {e.name}", e, "dir"))

            for e in all_entries:
                if e.is_file():
                    if is_image(e):
                        entries.append((f"   {e.name}", e, "image"))
                    elif is_video(e):
                        entries.append((f"   {e.name}", e, "video"))

            if not entries:
                entries.append(("  no media found", current, "empty"))

            # build display items
            display: list[tuple[str, str]] = []
            for label, _, kind in entries:
                if kind == "up":
                    colour = C_GREY
                elif kind == "dir":
                    colour = C_YELLOW
                elif kind in ("image", "video"):
                    colour = C_CYAN
                else:
                    colour = C_DIM
                display.append((label, colour))

            cols, lines = get_terminal_size()
            buf: list[str] = []

            # pagination
            max_visible = lines - 8
            sel = 0
            scroll = 0

            while True:
                buf = [CLEAR]

                # header
                path_str = str(current)
                if len(path_str) > cols - 4:
                    path_str = "..." + path_str[-(cols - 7) :]
                buf.append(move(0, 1) + C_GREEN + path_str + C_RESET)

                media_count = sum(1 for _, _, k in entries if k in ("image", "video"))
                count_str = (
                    f"{media_count} media files" if media_count else "no media files"
                )
                buf.append(move(1, 1) + C_GREY + count_str + C_RESET)
                buf.append(move(2, 1) + C_GREY + "─" * min(cols - 2, 60) + C_RESET)

                # visible entries
                visible = display[scroll : scroll + max_visible]
                for i, (label, colour) in enumerate(visible):
                    actual_i = scroll + i
                    row = 3 + i
                    if actual_i == sel:
                        buf.append(
                            move(row, 1) + C_GREEN + "▶ " + C_WHITE + label + C_RESET
                        )
                    else:
                        buf.append(move(row, 3) + colour + C_DIM + label + C_RESET)

                # footer
                footer = "↑↓ navigate   enter open   backspace go up   esc back"
                buf.append(
                    move(lines - 2, center_col(footer)) + C_GREY + footer + C_RESET
                )

                sys.stdout.write("".join(buf))
                sys.stdout.flush()

                key = get_key()

                if key == "up":
                    sel = max(0, sel - 1)
                    if sel < scroll:
                        scroll = sel

                elif key == "down":
                    sel = min(len(entries) - 1, sel + 1)
                    if sel >= scroll + max_visible:
                        scroll = sel - max_visible + 1

                elif key == "enter":
                    _, path, kind = entries[sel]
                    if kind in ("dir", "up"):
                        current = path
                        break  # reload folder
                    elif kind == "image":
                        all_images = [p for _, p, k in entries if k == "image"]

                        sys.stdout.write(SHOW_CUR)
                        view_image(path, all_images=all_images)
                        sys.stdout.write(HIDE_CUR)
                    elif kind == "video":
                        sys.stdout.write(SHOW_CUR)
                        play_video(path)
                        sys.stdout.write(HIDE_CUR)
                    # empty — do nothing

                elif key == "backspace":
                    if current.parent != current:
                        current = current.parent
                        break

                elif key in ("esc", "q"):
                    return None

    finally:
        sys.stdout.write(SHOW_CUR)


def run_path_input() -> Path | None:
    """Simple path input screen. Returns Path or None if cancelled."""
    cols, lines = get_terminal_size()
    value = ""
    error = ""

    sys.stdout.write(HIDE_CUR)

    try:
        while True:
            buf = [CLEAR]

            title = "open a file"
            subtitle = "enter a path to an image or video file"
            hint = "enter to open   esc to go back"

            title_row = lines // 2 - 4
            subtitle_row = title_row + 2
            input_row = subtitle_row + 2
            error_row = input_row + 2
            hint_row = error_row + 2

            buf.append(move(title_row, center_col(title)) + C_GREEN + title + C_RESET)
            buf.append(
                move(subtitle_row, center_col(subtitle)) + C_GREY + subtitle + C_RESET
            )

            # input box
            box_width = min(70, cols - 8)
            box_col = (cols - box_width) // 2
            box_str = value.ljust(box_width)[:box_width]
            buf.append(move(input_row, box_col - 1) + C_GREY + "│" + C_RESET)
            buf.append(move(input_row, box_col) + C_WHITE + box_str + C_RESET)
            buf.append(move(input_row, box_col + box_width) + C_GREY + "│" + C_RESET)
            buf.append(
                move(input_row - 1, box_col - 1)
                + C_GREY
                + "┌"
                + "─" * box_width
                + "┐"
                + C_RESET
            )
            buf.append(
                move(input_row + 1, box_col - 1)
                + C_GREY
                + "└"
                + "─" * box_width
                + "┘"
                + C_RESET
            )

            if error:
                buf.append(move(error_row, center_col(error)) + C_RED + error + C_RESET)

            buf.append(move(hint_row, center_col(hint)) + C_GREY + hint + C_RESET)

            # cursor
            cursor_col = box_col + min(len(value), box_width - 1)
            buf.append(move(input_row, cursor_col) + SHOW_CUR)

            sys.stdout.write("".join(buf))
            sys.stdout.flush()

            key = get_key()

            if key == "esc":
                return None

            elif key == "enter":
                path = Path(value.strip())
                if not value.strip():
                    error = "please enter a path"
                elif not path.exists():
                    error = "path does not exist"
                elif not path.is_file():
                    error = "not a valid file"
                elif path.suffix.lower() not in SUPPORTED_EXTS:
                    error = "unsupported file type"
                else:
                    return path

            elif key == "backspace":
                value = value[:-1]
                error = ""

            elif len(key) == 1:
                value += key
                error = ""

    finally:
        sys.stdout.write(HIDE_CUR)
