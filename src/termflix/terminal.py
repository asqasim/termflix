"""Low-level terminal helpers: ANSI codes, cursor movement and key input.

This module has no dependency on the TUI, so both the core library
(e.g. the video player) and the TUI screens can share it.
"""

from __future__ import annotations

import os
import select
import sys
import time
from contextlib import contextmanager
from typing import Callable, Iterator, overload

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


# ── Key input ──────────────────────────────────────────────────────────────────

# How long to wait for the rest of an escape sequence before deciding that a
# lone ESC byte was a real Esc keypress (arrow keys send ESC followed by more
# bytes almost instantly).
ESC_TIMEOUT = 0.05

# Safety bound so a malformed sequence can never make us read forever.
_MAX_CSI_LENGTH = 32

_ARROWS = {"A": "up", "B": "down", "C": "right", "D": "left"}
_WINDOWS_ARROWS = {b"H": "up", b"P": "down", b"K": "left", b"M": "right"}


def _decode_escape(
    read_byte: Callable[[], bytes], has_pending: Callable[[float], bool]
) -> str:
    """Decode what follows an ESC byte (POSIX terminals)."""
    if not has_pending(ESC_TIMEOUT):
        return "esc"  # nothing followed: the user pressed Esc itself

    introducer = read_byte()
    if introducer == b"[":  # CSI sequence: ESC [ <params> <final byte>
        for _ in range(_MAX_CSI_LENGTH):
            byte = read_byte()
            if b"@" <= byte <= b"~":  # final byte ends the sequence
                return _ARROWS.get(byte.decode("ascii"), "")
        return ""
    if introducer == b"O":  # SS3 sequence: ESC O <final byte> (application mode)
        return _ARROWS.get(read_byte().decode("ascii", errors="ignore"), "")
    return ""  # Alt+<key> or an unknown sequence: ignore it entirely


def _decode_utf8(first: bytes, read_byte: Callable[[], bytes]) -> str:
    """Decode one (possibly multi-byte) UTF-8 character starting at ``first``."""
    lead = first[0]
    if lead < 0x80:
        return first.decode("ascii")
    if lead >> 5 == 0b110:
        extra = 1
    elif lead >> 4 == 0b1110:
        extra = 2
    elif lead >> 3 == 0b11110:
        extra = 3
    else:  # stray continuation byte or invalid lead byte
        return ""
    data = first + b"".join(read_byte() for _ in range(extra))
    return data.decode("utf-8", errors="ignore")


def _decode_posix_key(
    read_byte: Callable[[], bytes], has_pending: Callable[[float], bool]
) -> str:
    """Turn raw terminal bytes into a key name or a typed character.

    Args:
        read_byte: Blocking read of exactly one byte.
        has_pending: Return True if another byte arrives within the timeout.
    """
    first = read_byte()
    if first == b"\x1b":
        return _decode_escape(read_byte, has_pending)
    if first in (b"\r", b"\n"):
        return "enter"
    if first in (b"\x7f", b"\x08"):
        return "backspace"
    return _decode_utf8(first, read_byte)


def _decode_windows_key(getch: Callable[[], bytes]) -> str:
    """Turn ``msvcrt.getch`` bytes into a key name or a typed character."""
    key = getch()
    if key in (b"\xe0", b"\x00"):  # extended key: a second byte identifies it
        return _WINDOWS_ARROWS.get(getch(), "")
    if key == b"\r":
        return "enter"
    if key == b"\x1b":
        return "esc"
    if key == b"\x08":
        return "backspace"
    return key.decode("utf-8", errors="ignore")


_session_active = False


@contextmanager
def keyboard_session() -> Iterator[None]:
    """Keep the terminal in single-key mode for many ``get_key`` calls.

    Without a session, every ``get_key`` call switches the terminal mode and
    back, which echoes typed characters in between. Use a session when reading
    keys in a loop (for example from a player thread). Output is not affected:
    unlike raw mode, newlines still return to column 0 and Ctrl+C still raises
    ``KeyboardInterrupt``. On Windows this does nothing.
    """
    global _session_active
    if sys.platform == "win32" or _session_active:
        yield
        return

    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd, termios.TCSADRAIN)
    _session_active = True
    try:
        yield
    finally:
        _session_active = False
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


@overload
def get_key(timeout: None = None) -> str: ...


@overload
def get_key(timeout: float) -> str | None: ...


def get_key(timeout: float | None = None) -> str | None:
    """Wait for a key press and return it as a string.

    Special keys are returned by name: ``up``, ``down``, ``left``, ``right``,
    ``enter``, ``esc`` and ``backspace``. Printable keys are returned as typed
    (including non-ASCII characters). Keys with no meaning to termflix, such as
    Delete, function keys or Alt combinations, are consumed and returned as an
    empty string so their bytes never leak into later reads.

    Args:
        timeout: Seconds to wait. ``None`` waits forever. If the time runs out
            before a key arrives, ``None`` is returned.

    Raises:
        EOFError: If standard input is closed (POSIX only).
    """
    if sys.platform == "win32":
        import msvcrt

        if timeout is not None:
            deadline = time.monotonic() + timeout
            while not msvcrt.kbhit():
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.01)
        return _decode_windows_key(msvcrt.getch)

    import termios
    import tty

    fd = sys.stdin.fileno()

    if _session_active:
        return _read_posix_key(fd, timeout)

    old = termios.tcgetattr(fd)
    try:
        # TCSADRAIN (not the default TCSAFLUSH) so that input typed or pasted
        # ahead of this call is kept instead of being discarded.
        tty.setraw(fd, termios.TCSADRAIN)
        return _read_posix_key(fd, timeout)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _read_posix_key(fd: int, timeout: float | None) -> str | None:
    if timeout is not None and not select.select([fd], [], [], timeout)[0]:
        return None

    def read_byte() -> bytes:
        # Read the descriptor directly: sys.stdin is buffered, which would hide
        # the rest of an escape sequence from select() and misread it as Esc.
        data = os.read(fd, 1)
        if not data:
            raise EOFError("standard input closed")
        return data

    def has_pending(wait: float) -> bool:
        return bool(select.select([fd], [], [], wait)[0])

    return _decode_posix_key(read_byte, has_pending)
