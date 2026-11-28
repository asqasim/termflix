import sys

import pytest

from termflix.terminal import (
    _decode_posix_key,
    _decode_windows_key,
    center_col,
    move,
)


def test_move_is_zero_based_and_emits_one_based_ansi():
    assert move(0, 0) == "\033[1;1H"
    assert move(4, 9) == "\033[5;10H"


def test_center_col_centers_text():
    assert center_col("abcd", 10) == 3


def test_center_col_never_negative():
    assert center_col("x" * 50, 10) == 0


def test_center_col_defaults_to_terminal_width(monkeypatch):
    monkeypatch.setattr("termflix.terminal.get_terminal_size", lambda: (20, 5))
    assert center_col("abcd") == 8


# ── key decoding (pure, no terminal needed) ────────────────────────────────────


def _posix_key(data: bytes, pending: bool | None = None) -> str:
    """Decode ``data`` with a fake byte source.

    ``pending`` forces what ``has_pending`` reports; by default it is True
    while unread bytes remain, like a real terminal.
    """
    stream = iter(data)
    remaining = len(data)

    def read_byte() -> bytes:
        nonlocal remaining
        remaining -= 1
        return bytes([next(stream)])

    def has_pending(timeout: float) -> bool:
        return remaining > 0 if pending is None else pending

    return _decode_posix_key(read_byte, has_pending)


def test_lone_escape_is_esc():
    assert _posix_key(b"\x1b") == "esc"


@pytest.mark.parametrize(
    "data, expected",
    [
        (b"\x1b[A", "up"),
        (b"\x1b[B", "down"),
        (b"\x1b[C", "right"),
        (b"\x1b[D", "left"),
        (b"\x1bOA", "up"),  # application cursor mode
        (b"\x1b[1;5C", "right"),  # Ctrl+Right still means right
    ],
)
def test_arrow_sequences(data, expected):
    assert _posix_key(data) == expected


@pytest.mark.parametrize(
    "data",
    [b"\x1b[3~", b"\x1b[5~", b"\x1b[15~", b"\x1bOP", b"\x1bx", b"\x1b[200~"],
)
def test_unknown_sequences_are_fully_consumed(data):
    # Delete, PgUp, F5, F1, Alt+x, ... must neither act as Esc nor leak bytes.
    stream = iter(data)
    remaining = len(data)

    def read_byte():
        nonlocal remaining
        remaining -= 1
        return bytes([next(stream)])

    assert _decode_posix_key(read_byte, lambda t: remaining > 0) == ""
    assert remaining == 0


def test_runaway_sequence_is_bounded():
    # An endless run of parameter bytes must terminate instead of hanging.
    reads = []

    def read_byte():
        reads.append(1)
        return b"\x1b" if len(reads) == 1 else (b"[" if len(reads) == 2 else b"0")

    assert _decode_posix_key(read_byte, lambda t: True) == ""
    assert len(reads) < 100


@pytest.mark.parametrize(
    "data, expected",
    [
        (b"\r", "enter"),
        (b"\n", "enter"),
        (b"\x7f", "backspace"),
        (b"\x08", "backspace"),
        (b"q", "q"),
        (b" ", " "),
        ("é".encode(), "é"),
        ("€".encode(), "€"),
        ("😀".encode(), "😀"),
        (b"\x80", ""),  # stray continuation byte
    ],
)
def test_plain_keys(data, expected):
    assert _posix_key(data) == expected


@pytest.mark.parametrize(
    "data, expected",
    [
        ([b"\xe0", b"H"], "up"),
        ([b"\xe0", b"P"], "down"),
        ([b"\xe0", b"K"], "left"),
        ([b"\xe0", b"M"], "right"),
        ([b"\x00", b"H"], "up"),  # numpad/function prefix
        ([b"\xe0", b"S"], ""),  # Delete: swallowed, second byte not leaked
        ([b"\x00", b";"], ""),  # F1
        ([b"\r"], "enter"),
        ([b"\x1b"], "esc"),
        ([b"\x08"], "backspace"),
        ([b"x"], "x"),
    ],
)
def test_windows_keys(data, expected):
    queue = list(data)
    assert _decode_windows_key(lambda: queue.pop(0)) == expected
    assert queue == []


# ── real terminal behaviour (POSIX only) ───────────────────────────────────────

_CHILD = """
import sys
from termflix.terminal import get_key
for _ in range(int(sys.argv[1])):
    sys.stdout.write("GOT:" + repr(get_key()) + "\\r\\n")
    sys.stdout.flush()
"""


def _keys_from_real_tty(keys: bytes, count: int, delay: float = 0.3) -> list[str]:
    import os
    import pty
    import select
    import time
    from pathlib import Path

    import termflix

    src = str(Path(termflix.__file__).resolve().parent.parent)
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["PYTHONPATH"] = src
        os.execvp(sys.executable, [sys.executable, "-c", _CHILD, str(count)])
    try:
        time.sleep(delay)
        os.write(fd, keys)
        out = b""
        deadline = time.time() + 5
        while time.time() < deadline and out.count(b"GOT:") < count:
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    out += os.read(fd, 4096)
                except OSError:
                    break
        return [
            line.split("GOT:")[1].strip()
            for line in out.decode(errors="replace").splitlines()
            if "GOT:" in line
        ]
    finally:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")


@posix_only
def test_real_tty_lone_escape_does_not_block():
    assert _keys_from_real_tty(b"\x1b", 1) == ["'esc'"]


@posix_only
def test_real_tty_arrow_and_delete_do_not_leak():
    # up-arrow, Delete (swallowed), then 'x' must arrive as exactly three keys.
    assert _keys_from_real_tty(b"\x1b[A\x1b[3~x", 3) == ["'up'", "''", "'x'"]


@posix_only
def test_real_tty_pasted_text_is_not_lost():
    pasted = "/tmp/é".encode()
    assert _keys_from_real_tty(pasted, 6) == ["'/'", "'t'", "'m'", "'p'", "'/'", "'é'"]


@posix_only
def test_real_tty_timeout_returns_none_then_key_still_works():
    from .pty_helpers import run_in_pty

    code = """
import sys
from termflix.terminal import get_key
first = get_key(timeout=0.2)
second = get_key(timeout=5)
sys.stdout.write("R:" + repr(first) + "," + repr(second) + "\\r\\nDONE\\r\\n")
"""
    out = run_in_pty(code, keys=[(0.6, b"\x1b[B")])
    assert "R:None,'down'" in out


@posix_only
def test_real_tty_keyboard_session_reads_keys_and_restores_terminal():
    from .pty_helpers import run_in_pty

    code = """
import sys, termios
from termflix.terminal import get_key, keyboard_session

def echo():
    return bool(termios.tcgetattr(0)[3] & termios.ECHO)

before = echo()
with keyboard_session():
    during = echo()
    keys = [get_key(timeout=5), get_key(timeout=5), get_key(timeout=0.2)]
after = echo()
sys.stdout.write("S:" + repr((before, during, after, keys)) + "\\r\\nDONE\\r\\n")
"""
    out = run_in_pty(code, keys=[(0.4, b"\x1b[A"), (0.0, b"q")])
    assert "S:(True, False, True, ['up', 'q', None])" in out
