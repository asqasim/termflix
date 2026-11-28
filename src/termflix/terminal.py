"""Low-level terminal helpers: ANSI codes, cursor movement and key input.

This module has no dependency on the TUI, so both the core library
(e.g. the video player) and the TUI screens can share it.
"""

from __future__ import annotations

import sys

from termflix.compat import get_terminal_size

# ── ANSI ───────────────────────────────────────────────────────────────────────

C_GREEN = "\033[92m"
C_WHITE = "\033[97m"
C_GREY = "\033[90m"
C_DIM = "\033[2m"
C_YELLOW = "\033[93m"
C_ORANGE = "\033[33m"
C_CYAN = "\033[96m"
C_RED = "\033[91m"
C_RESET = "\033[0m"
CLEAR = "\033[2J\033[H"
HIDE_CUR = "\033[?25l"
SHOW_CUR = "\033[?25h"


def move(row: int, col: int) -> str:
    """Return the ANSI sequence moving the cursor to a 0-based (row, col)."""
    return f"\033[{row + 1};{col + 1}H"


def center_col(text: str, term_cols: int | None = None) -> int:
    """Return the left column that horizontally centers ``text``.

    Args:
        text: The text to center.
        term_cols: Terminal width. Defaults to the current terminal width.
    """
    if term_cols is None:
        term_cols = get_terminal_size()[0]
    return max(0, (term_cols - len(text)) // 2)


def get_key() -> str:
    """Read a single keypress and return it as a string.

    Special keys are returned by name: ``up``, ``down``, ``left``, ``right``,
    ``enter``, ``esc`` and ``backspace``. Anything else is returned as typed.
    """
    if sys.platform == "win32":
        import msvcrt

        key = msvcrt.getch()
        if key == b"\xe0":  # arrow keys on windows send two bytes
            key2 = msvcrt.getch()
            return {b"H": "up", b"P": "down", b"K": "left", b"M": "right"}.get(key2, "")
        if key == b"\r":
            return "enter"
        if key == b"\x1b":
            return "esc"
        if key == b"\x08":
            return "backspace"
        return key.decode("utf-8", errors="ignore")
    else:
        import termios
        import tty

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                ch2 = sys.stdin.read(1)
                if ch2 == "[":
                    ch3 = sys.stdin.read(1)
                    return {"A": "up", "B": "down", "C": "right", "D": "left"}.get(
                        ch3, "esc"
                    )
                return "esc"
            if ch == "\r" or ch == "\n":
                return "enter"
            if ch == "\x7f":
                return "backspace"
            return ch
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
