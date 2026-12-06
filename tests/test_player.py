import atexit
import os
import shutil
import sys
import tempfile
import threading
import time

import cv2
import numpy as np
import pytest

from termflix.image import RenderMode
from termflix.video import (
    VideoMetadata,
    VideoPlayer,
    open_video,
    release_video,
)

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")

_TMP = tempfile.mkdtemp(prefix="termflix-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
_videos: dict[int, str] = {}


def make_video(frames: int, fps: int = 30) -> str:
    """Create (once) a tiny 64x48 video with ``frames`` frames and return its path."""
    if frames not in _videos:
        path = os.path.join(_TMP, f"video-{frames}.avi")
        writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), fps, (64, 48))
        for i in range(frames):
            frame = np.zeros((48, 64, 3), dtype=np.uint8)
            frame[:, :, 1] = (i * 3) % 256
            frame[:, (i % 64) :, 2] = 200
            writer.write(frame)
        writer.release()
        _videos[frames] = path
    return _videos[frames]


def _player(frame_count: int = 1000, position: int = 0) -> VideoPlayer:
    player = VideoPlayer("unused.mp4")
    player.metadata = VideoMetadata(
        fps=24, frame_count=frame_count, width=640, height=360
    )
    player._position = position
    return player


# ── seek logic ─────────────────────────────────────────────────────────────────


def test_seek_is_relative_to_displayed_frame():
    player = _player(position=100)
    player._request_seek(120)
    assert player._pending_seek == 220


def test_repeated_seeks_accumulate():
    player = _player(position=100)
    player._request_seek(120)
    player._request_seek(120)
    player._request_seek(-60)
    assert player._pending_seek == 100 + 120 + 120 - 60


def test_seek_is_clamped_to_the_video():
    player = _player(frame_count=500, position=480)
    player._request_seek(1000)
    assert player._pending_seek == 499
    player._request_seek(-5000)
    assert player._pending_seek == 0


def test_seek_without_known_frame_count_only_clamps_at_zero():
    player = _player(frame_count=0, position=10)
    player._request_seek(5000)
    assert player._pending_seek == 5010
    player._request_seek(-99999)
    assert player._pending_seek == 0


def test_put_gives_up_instead_of_blocking_when_stopped():
    player = _player()
    queue = player._raw_queue
    for i in range(queue.maxsize):
        queue.put(i)
    player._stop_event.set()
    assert player._put(queue, "x") is False  # would hang forever before


def test_play_missing_file_raises():
    with pytest.raises(FileNotFoundError):
        VideoPlayer("definitely-missing.mp4").play()


# ── pipeline ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", [RenderMode.ASCII, RenderMode.BRAILLE])
def test_reader_queues_small_frames_not_full_size_ones(mode):
    # A 4K frame is ~25 MB; the queue must hold terminal-sized frames instead.
    player = VideoPlayer(make_video(30), mode=mode)
    cap, player.metadata = open_video(player.path)
    thread = threading.Thread(target=player._reader, args=(cap,), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while player._raw_queue.empty() and time.monotonic() < deadline:
            time.sleep(0.01)
        generation, index, width, frame = player._raw_queue.get_nowait()
    finally:
        player._stop_event.set()
        thread.join(timeout=2)
        release_video(cap)

    assert (generation, index) == (0, 0)
    expected_columns = width * 2 if mode == RenderMode.BRAILLE else width
    assert frame.shape[1] == expected_columns
    assert frame.nbytes < 100_000


# ── real terminal ──────────────────────────────────────────────────────────────

_PLAY = """
import sys
from termflix.terminal import get_key
from termflix.video import VideoPlayer

# Record which frame was on screen at the moment each seek was requested.
SEEN = []
_original = VideoPlayer._request_seek


def _spy(self, delta):
    with self._lock:
        SEEN.append(self._position)
    _original(self, delta)


VideoPlayer._request_seek = _spy

player = VideoPlayer(sys.argv[1])
player.play()
sys.stdout.write("\\r\\nENDED\\r\\n"); sys.stdout.flush()
sys.stdout.write("KEY:" + repr(get_key(timeout=5)) + "\\r\\n")
sys.stdout.write("POS:" + str(player._position) + "\\r\\n")
sys.stdout.write("FROM:" + ",".join(map(str, SEEN)) + "\\r\\nDONE\\r\\n")
sys.stdout.flush()
"""


@posix_only
def test_key_after_video_ends_is_not_stolen_by_the_player():
    from .pty_helpers import run_in_pty

    out = run_in_pty(_PLAY, make_video(30), keys=[(b"ENDED", b"x")])
    assert "KEY:'x'" in out


@posix_only
def test_quit_key_stops_playback_quickly_and_cleanly():
    from .pty_helpers import run_in_pty

    out = run_in_pty(_PLAY, make_video(600), keys=[(1.0, b"q"), (b"ENDED", b"z")])
    assert "Traceback" not in out
    assert "KEY:'z'" in out


@posix_only
def test_esc_quits_playback():
    from .pty_helpers import run_in_pty

    keys = [(1.0, b"\x1b"), (b"ENDED", b"z")]
    out = run_in_pty(_PLAY, make_video(600), keys=keys)
    assert "KEY:'z'" in out


@posix_only
def test_seek_right_jumps_from_the_displayed_frame():
    from .pty_helpers import run_in_pty

    # 30 fps, so one jump is 150 frames. Seek once, play a little, then quit.
    out = run_in_pty(
        _PLAY,
        make_video(900),
        keys=[(1.0, b"\x1b[C"), (0.5, b"q"), (b"ENDED", b"z")],
    )
    seek_from = int(out.split("FROM:")[1].split()[0])
    position = int(out.split("POS:")[1].split()[0])
    # We land exactly one jump after the frame that was on screen, plus however
    # much played afterwards (about half a second, so well under 30 frames).
    # Measuring from the reader's position instead would add ~48 more frames.
    assert seek_from + 150 <= position <= seek_from + 150 + 30, (seek_from, position)


@posix_only
def test_pause_seek_and_quit_do_not_crash():
    from .pty_helpers import run_in_pty

    out = run_in_pty(
        _PLAY,
        make_video(900),
        keys=[
            (0.8, b" "),
            (0.3, b"\x1b[C"),
            (0.1, b"\x1b[D"),
            (0.1, b"\x1b[3~"),
            (0.3, b" "),
            (0.5, b"q"),
            (b"ENDED", b"z"),
        ],
    )
    assert "Traceback" not in out
    assert "KEY:'z'" in out


_PLAY_TWICE = """
import sys
from termflix.video import VideoPlayer

player = VideoPlayer(sys.argv[1])
player.play()
first = player._position
player.play()
second = player._position
sys.stdout.write("\\r\\nPOS:" + str(first) + "," + str(second) + "\\r\\nDONE\\r\\n")
"""


@posix_only
def test_player_can_be_played_twice():
    from .pty_helpers import run_in_pty

    out = run_in_pty(_PLAY_TWICE, make_video(30))
    assert "Traceback" not in out
    first, second = out.split("POS:")[1].split()[0].split(",")
    assert int(first) > 20 and int(second) > 20  # both runs reached the end


@posix_only
def test_terminal_state_is_restored_after_playback():
    from .pty_helpers import run_in_pty

    code = """
import sys, termios
from termflix.video import VideoPlayer

before = termios.tcgetattr(0)
VideoPlayer(sys.argv[1]).play()
after = termios.tcgetattr(0)
sys.stdout.write("\\r\\nSAME:" + str(before == after) + "\\r\\nDONE\\r\\n")
"""
    out = run_in_pty(code, make_video(30))
    assert "SAME:True" in out
    assert "\x1b[?25h" in out  # cursor shown again


_SLOW_RENDER = """
import sys, time
import termflix.video as video

real = video.frame_to_ascii


def slow(*args, **kwargs):
    time.sleep(0.05)  # 20 frames/s at best, for a 30 frames/s video
    return real(*args, **kwargs)


video.frame_to_ascii = slow
player = video.VideoPlayer(sys.argv[1])
started = time.perf_counter()
player.play()
elapsed = time.perf_counter() - started
sys.stdout.write("\\r\\nELAPSED:%.2f\\r\\nDONE\\r\\n" % elapsed)
"""


@posix_only
def test_video_keeps_its_speed_when_rendering_is_too_slow():
    from .pty_helpers import run_in_pty

    # 90 frames at 30 fps is 3 s of video. Rendering only manages 20 fps, so
    # without frame skipping this would take about 4.5 s.
    out = run_in_pty(_SLOW_RENDER, make_video(90))
    elapsed = float(out.split("ELAPSED:")[1].split()[0])
    assert 2.5 <= elapsed <= 3.9, elapsed
