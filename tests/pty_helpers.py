"""Run a Python snippet inside a real pseudo-terminal (POSIX only)."""

from __future__ import annotations

import fcntl
import os
import pty
import select
import struct
import sys
import termios
import time
from pathlib import Path

import termflix


def run_in_pty(
    code: str,
    *args: str,
    keys: list[tuple[float | bytes, bytes]] = (),
    until: bytes = b"DONE",
    timeout: float = 30.0,
    size: tuple[int, int] = (30, 100),
) -> str:
    """Run ``code`` in a pty, send ``keys`` and return everything it printed.

    Each entry of ``keys`` is ``(when, data)``. ``when`` is either a number of
    seconds to wait after the previous key (or the start), or a bytes marker to
    wait for in the output. Stops once ``until`` appears in the output.
    """
    src = str(Path(termflix.__file__).resolve().parent.parent)
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["PYTHONPATH"] = src
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", size[0], size[1], 0, 0))
        os.execvp(sys.executable, [sys.executable, "-c", code, *args])

    pending = list(keys)
    out = b""
    started = time.monotonic()
    clock = started  # time of the last key (or the start)
    try:
        while time.monotonic() - started < timeout and until not in out:
            if select.select([fd], [], [], 0.05)[0]:
                try:
                    out += os.read(fd, 65536)
                except OSError:
                    break
            if pending:
                when, data = pending[0]
                ready = (
                    when in out
                    if isinstance(when, bytes)
                    else time.monotonic() - clock >= when
                )
                if ready:
                    os.write(fd, data)
                    pending.pop(0)
                    clock = time.monotonic()
        # collect any trailing output
        while select.select([fd], [], [], 0.2)[0]:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
        return out.decode(errors="replace")
    finally:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)
