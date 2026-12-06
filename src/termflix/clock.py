"""A playback clock that maps wall-clock time to video frame numbers."""

from __future__ import annotations

import threading
import time
from typing import Callable


class PlaybackClock:
    """Tell when each frame of a fixed-frame-rate video is due.

    The clock is *anchored* by ``start(frame)``: that frame is due right now,
    and every other frame is due ``1 / fps`` seconds apart from it. Pausing
    freezes the clock and resuming shifts every due time by the paused duration.

    It is thread-safe, so the display, renderer and input threads can share it.

    Args:
        fps: Frames per second of the video.
        now: Time source in seconds. Only replaced in tests.
    """

    def __init__(self, fps: float, *, now: Callable[[], float] = time.perf_counter):
        if fps <= 0:
            raise ValueError(f"fps must be positive, got {fps}")
        self._fps = fps
        self._now = now
        self._lock = threading.Lock()
        self._anchor_time: float | None = None
        self._anchor_frame = 0
        self._paused_at: float | None = None

    @property
    def started(self) -> bool:
        """True once ``start`` has been called."""
        with self._lock:
            return self._anchor_time is not None

    def start(self, frame: int) -> None:
        """Anchor the clock: ``frame`` is due now."""
        with self._lock:
            self._anchor_time = self._now()
            self._anchor_frame = frame
            self._paused_at = None

    def pause(self) -> None:
        """Freeze the clock. Does nothing if it is not running."""
        with self._lock:
            if self._anchor_time is not None and self._paused_at is None:
                self._paused_at = self._now()

    def resume(self) -> None:
        """Unfreeze the clock, delaying every frame by the time spent paused."""
        with self._lock:
            if self._anchor_time is not None and self._paused_at is not None:
                self._anchor_time += self._now() - self._paused_at
                self._paused_at = None

    def due_time(self, frame: int) -> float | None:
        """Time (on the clock's time source) when ``frame`` is due.

        None if the clock has not been started.
        """
        with self._lock:
            return self._due(frame)

    def lag(self, frame: int) -> float:
        """Seconds ``frame`` is late; negative if it is early.

        Returns 0.0 while the clock is not started or is paused, so nothing
        counts as late when there is no running timeline.
        """
        with self._lock:
            if self._paused_at is not None:
                return 0.0
            due = self._due(frame)
            return 0.0 if due is None else self._now() - due

    def _due(self, frame: int) -> float | None:
        if self._anchor_time is None:
            return None
        return self._anchor_time + (frame - self._anchor_frame) / self._fps
