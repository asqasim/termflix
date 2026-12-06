from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from queue import Empty, Full, Queue
from typing import Any, Callable, Generator

import cv2
from PIL import Image

from termflix.clock import PlaybackClock
from termflix.compat import get_terminal_size
from termflix.image import RenderMode, frame_to_ascii, resize_frame
from termflix.terminal import (
    C_RESET,
    CLEAR,
    HIDE_CUR,
    SHOW_CUR,
    get_key,
    keyboard_session,
)

MAX_RENDER_WIDTH = 300  # beyond this zoom level, stop auto-adjusting
SEEK_SECONDS = 5  # how far the arrow keys jump
INPUT_POLL_SECONDS = 0.1  # how often the input thread checks for shutdown
QUEUE_POLL_SECONDS = 0.1  # how often blocked queue operations check for shutdown
MAX_LAG_SECONDS = 2.0  # further behind than this, resync instead of catching up


class VideoMetadata:
    """Holds metadata extracted from a video file."""

    def __init__(self, fps: float, frame_count: int, width: int, height: int) -> None:
        self.fps = fps
        self.frame_count = frame_count
        self.width = width
        self.height = height
        self.duration = frame_count / fps if fps > 0 else 0.0

    def __repr__(self) -> str:
        return (
            f"VideoMetadata("
            f"fps={self.fps:.2f}, "
            f"frames={self.frame_count}, "
            f"resolution={self.width}x{self.height}, "
            f"duration={self.duration:.2f}s)"
        )


def open_video(path: str | Path) -> tuple[cv2.VideoCapture, VideoMetadata]:
    """Open a video file and return a capture object with its metadata.

    Args:
        path: Path to the video file.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the file cannot be opened as a video.

    Returns:
        A tuple of (VideoCapture, VideoMetadata).
    """
    path = Path(path)

    if not path.exists():
        raise FileNotFoundError(f"Video file not found: {path}")

    cap = cv2.VideoCapture(str(path))

    if not cap.isOpened():
        raise ValueError(f"File could not be opened as a video: {path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    metadata = VideoMetadata(
        fps=fps,
        frame_count=frame_count,
        width=width,
        height=height,
    )

    return cap, metadata


def get_frame_at(cap: cv2.VideoCapture, frame_index: int) -> Image.Image:
    """Extract a single frame at a specific index.

    Args:
        cap: An open cv2.VideoCapture object.
        frame_index: The frame index to extract.

    Raises:
        ValueError: If the frame could not be read.

    Returns:
        A Pillow Image of the frame.
    """
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
    success, frame_bgr = cap.read()

    if not success:
        raise ValueError(f"Could not read frame at index {frame_index}")

    frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    return Image.fromarray(frame_rgb)


def release_video(cap: cv2.VideoCapture) -> None:
    """Release a VideoCapture object and free its resources.

    Args:
        cap: An open cv2.VideoCapture object.
    """
    cap.release()


def extract_frames(
    cap: cv2.VideoCapture,
    *,
    start_frame: int = 0,
    end_frame: int | None = None,
    step: int = 1,
) -> Generator[tuple[int, Image.Image], None, None]:
    """Yield frames one at a time from a VideoCapture as Pillow images.

    Args:
        cap: An open cv2.VideoCapture object.
        start_frame: Frame index to start from. Defaults to 0.
        end_frame: Frame index to stop at exclusive. None means end of video.
        step: Yield every nth frame. Defaults to 1.

    Yields:
        A tuple of (frame_index, PIL Image) for each frame.
    """
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    end = end_frame if end_frame is not None else total_frames
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    for frame_index in range(start_frame, end, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        success, frame_bgr = cap.read()

        if not success:
            break

        frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        yield frame_index, Image.fromarray(frame_rgb)


def _current_render_width() -> int:
    """Return clamped terminal width for rendering.

    Clamps between 20 and MAX_RENDER_WIDTH so extreme zoom-out
    doesn't keep increasing resolution and slowing playback.
    """
    columns, _ = get_terminal_size()
    return max(20, min(columns, MAX_RENDER_WIDTH))


class VideoPlayer:
    """Play a video in the terminal.

    Playback is a pipeline of threads: a reader decodes and shrinks frames, a
    renderer turns them into text, and the calling thread displays them. A fourth
    thread reads the keyboard. Every frame carries a *generation* number that
    changes on each seek, so frames decoded before a seek are discarded.

    Frames are shown on a clock (see ``PlaybackClock``), not by sleeping between
    them. If rendering cannot keep up, late frames are skipped so the video keeps
    its real speed, at a lower frame rate.

    Keys: ``space`` pause, ``left``/``right`` seek 5 seconds, ``q``/``esc`` quit.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        colored: bool = False,
        mode: str = RenderMode.ASCII,
        raw_buffer_size: int = 32,
        rendered_buffer_size: int = 16,
    ) -> None:
        self.path = path
        self.colored = colored
        self.mode = mode
        self.metadata: VideoMetadata | None = None

        self._raw_buffer_size = raw_buffer_size
        self._rendered_buffer_size = rendered_buffer_size
        self._reset()

    def _reset(self) -> None:
        """Create fresh playback state, so a player can be played again."""
        self._raw_queue: Queue = Queue(maxsize=self._raw_buffer_size)
        self._rendered_queue: Queue = Queue(maxsize=self._rendered_buffer_size)
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()  # set = paused
        self._lock = threading.Lock()  # guards the three fields below
        self._generation = 0  # bumped by the reader on every seek
        self._pending_seek: int | None = None  # frame index to jump to
        self._position = 0  # index of the frame currently on screen
        self._error: BaseException | None = None
        self._clock: PlaybackClock | None = None

    # ── public API ─────────────────────────────────────────────────────────────

    def play(self) -> None:
        """Play the video until it ends or the user quits. Blocks until done.

        Raises:
            FileNotFoundError: If the file does not exist.
            ValueError: If the file cannot be opened as a video.
        """
        self._reset()
        cap, self.metadata = open_video(self.path)
        self._clock = PlaybackClock(self.metadata.fps)

        threads = [
            threading.Thread(target=self._guard, args=(self._reader, cap), daemon=True),
            threading.Thread(target=self._guard, args=(self._renderer,), daemon=True),
            threading.Thread(target=self._guard, args=(self._input,), daemon=True),
        ]

        try:
            with keyboard_session():
                for thread in threads:
                    thread.start()
                self._display()
        finally:
            self._stop_event.set()
            for thread in threads:
                thread.join(timeout=2)
            release_video(cap)
            sys.stdout.write(C_RESET + SHOW_CUR)
            sys.stdout.flush()

        if self._error is not None:
            raise self._error

    # ── helpers ────────────────────────────────────────────────────────────────

    def _guard(self, target: Callable[..., None], *args: Any) -> None:
        """Run a thread body; on failure stop playback and remember the error."""
        try:
            target(*args)
        except BaseException as error:  # noqa: BLE001 - re-raised from play()
            self._error = error
            self._stop_event.set()

    def _put(self, queue: Queue, item: Any) -> bool:
        """Put ``item`` on ``queue``, giving up if playback stops. True on success."""
        while not self._stop_event.is_set():
            try:
                queue.put(item, timeout=QUEUE_POLL_SECONDS)
                return True
            except Full:
                continue
        return False

    @staticmethod
    def _drain(queue: Queue) -> None:
        while True:
            try:
                queue.get_nowait()
            except Empty:
                return

    def _current_generation(self) -> int:
        with self._lock:
            return self._generation

    def _request_seek(self, delta_frames: int) -> None:
        """Ask the reader to jump relative to what is on screen right now.

        Repeated requests before the reader reacts add up instead of replacing
        each other.
        """
        assert self.metadata is not None
        last = self.metadata.frame_count - 1
        with self._lock:
            pending = self._pending_seek
            base = self._position if pending is None else pending
            target = max(0, base + delta_frames)
            if last >= 0:
                target = min(last, target)
            self._pending_seek = target

    # ── threads ────────────────────────────────────────────────────────────────

    def _toggle_pause(self) -> None:
        assert self._clock is not None
        if self._pause_event.is_set():
            self._clock.resume()  # shift the timeline before frames flow again
            self._pause_event.clear()
        else:
            self._clock.pause()
            self._pause_event.set()

    def _input(self) -> None:
        """Thread: read keypresses until playback stops."""
        assert self.metadata is not None
        jump = max(1, int(self.metadata.fps * SEEK_SECONDS))

        while not self._stop_event.is_set():
            key = get_key(timeout=INPUT_POLL_SECONDS)

            if key is None:
                continue
            if key == " ":
                self._toggle_pause()
            elif key == "right":
                self._request_seek(jump)
            elif key == "left":
                self._request_seek(-jump)
            elif key in ("q", "esc"):
                self._stop_event.set()

    def _reader(self, cap: cv2.VideoCapture) -> None:
        """Thread: decode frames and queue them as (generation, index, width, frame).

        Frames are shrunk to the terminal width before they are queued, so the
        queue holds a few kilobytes per frame instead of a full decoded frame.
        At the end of the video the reader queues an end marker (frame ``None``)
        and keeps running, so a seek after the end still works.
        """
        assert self.metadata is not None
        total = self.metadata.frame_count
        next_frame = 0
        ended = False

        while not self._stop_event.is_set():
            with self._lock:
                target, self._pending_seek = self._pending_seek, None
                if target is not None:
                    self._generation += 1
                generation = self._generation

            if target is not None:
                next_frame = target
                ended = False
                cap.set(cv2.CAP_PROP_POS_FRAMES, target)
                self._drain(self._raw_queue)  # don't make the renderer chew stale frames

            if ended or self._pause_event.is_set():
                time.sleep(0.05)
                continue

            success, frame_bgr = (False, None)
            if total <= 0 or next_frame < total:
                success, frame_bgr = cap.read()

            if not success:
                ended = True
                self._put(self._raw_queue, (generation, next_frame, 0, None))
                continue

            # Shrink first, then convert colours: converting a full-size frame
            # costs milliseconds, converting the small one costs microseconds.
            width = _current_render_width()
            small_bgr = resize_frame(frame_bgr, width, mode=self.mode)
            small_rgb = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2RGB)
            if not self._put(self._raw_queue, (generation, next_frame, width, small_rgb)):
                break
            next_frame += 1

    def _renderer(self) -> None:
        """Thread: turn small frames into text frames."""
        assert self.metadata is not None and self._clock is not None
        frame_duration = 1.0 / self.metadata.fps

        while not self._stop_event.is_set():
            try:
                generation, index, width, frame = self._raw_queue.get(
                    timeout=QUEUE_POLL_SECONDS
                )
            except Empty:
                continue

            if generation != self._current_generation():
                continue  # decoded before a seek

            if frame is None:  # end of video
                self._put(self._rendered_queue, (generation, index, width, None))
                continue

            # Falling behind: skip a late frame without rendering it, but only
            # when a newer one is already waiting, so we never starve the display.
            lag = self._clock.lag(index)
            if frame_duration < lag <= MAX_LAG_SECONDS and not self._raw_queue.empty():
                continue

            text = frame_to_ascii(frame, colored=self.colored, mode=self.mode)
            self._put(self._rendered_queue, (generation, index, width, text))

    def _display(self) -> None:
        """Show rendered frames when they are due (on the calling thread)."""
        assert self.metadata is not None and self._clock is not None
        clock = self._clock
        frame_duration = 1.0 / self.metadata.fps
        shown_generation = -1
        paused_shown = False

        sys.stdout.write(CLEAR + HIDE_CUR)
        sys.stdout.flush()

        try:
            while not self._stop_event.is_set():
                if self._pause_event.is_set():
                    if not paused_shown:
                        _, lines = get_terminal_size()
                        sys.stdout.write(
                            f"\033[{lines};0H\033[K\033[93m ⏸paused — q quit\033[0m"
                        )
                        sys.stdout.flush()
                        paused_shown = True
                    time.sleep(0.05)
                    continue
                paused_shown = False

                try:
                    generation, index, width, text = self._rendered_queue.get(
                        timeout=QUEUE_POLL_SECONDS
                    )
                except Empty:
                    continue

                if generation != self._current_generation():
                    continue  # rendered before a seek
                if text is None:  # end of video
                    break
                if width != _current_render_width():
                    continue  # drawn for a different terminal size

                if generation != shown_generation or not clock.started:
                    clock.start(index)  # first frame, or first frame after a seek
                    shown_generation = generation
                else:
                    lag = clock.lag(index)
                    if lag > MAX_LAG_SECONDS:
                        clock.start(index)  # hopelessly behind: resync, don't race
                    elif lag > frame_duration and not self._rendered_queue.empty():
                        continue  # late, and a newer frame is waiting: skip it
                    elif lag < 0:
                        self._stop_event.wait(-lag)  # early: wait until it is due
                        if self._stop_event.is_set():
                            break

                with self._lock:
                    self._position = index

                sys.stdout.write("\033[H" + text)
                _, lines = get_terminal_size()
                sys.stdout.write(
                    f"\033[{lines};0H\033[K\033[90m"
                    f"  space pause  ←→ seek {SEEK_SECONDS}s  q quit"
                    f"\033[0m"
                )
                sys.stdout.flush()

        except KeyboardInterrupt:
            pass
