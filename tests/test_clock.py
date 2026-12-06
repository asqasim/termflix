import pytest

from termflix.clock import PlaybackClock


class FakeTime:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _clock(fps: float = 10.0) -> tuple[PlaybackClock, FakeTime]:
    t = FakeTime()
    return PlaybackClock(fps, now=t), t


def test_not_started_has_no_schedule():
    clock, _ = _clock()
    assert not clock.started
    assert clock.due_time(5) is None
    assert clock.lag(5) == 0.0


def test_start_anchors_the_timeline():
    clock, t = _clock(fps=10)
    clock.start(10)
    assert clock.started
    assert clock.due_time(10) == pytest.approx(100.0)
    assert clock.due_time(15) == pytest.approx(100.5)
    assert clock.due_time(0) == pytest.approx(99.0)


def test_lag_is_positive_when_late_and_negative_when_early():
    clock, t = _clock(fps=10)
    clock.start(0)
    t.now = 100.7
    assert clock.lag(5) == pytest.approx(0.2)  # due at 100.5
    assert clock.lag(10) == pytest.approx(-0.3)  # due at 101.0


def test_pause_freezes_and_resume_shifts_the_timeline():
    clock, t = _clock(fps=10)
    clock.start(0)
    t.now = 101.0
    clock.pause()
    t.now = 104.0  # three seconds paused
    assert clock.lag(10) == 0.0  # nothing is late while paused
    clock.resume()
    assert clock.due_time(20) == pytest.approx(100.0 + 2.0 + 3.0)


def test_pause_twice_and_resume_without_pause_are_harmless():
    clock, t = _clock(fps=10)
    clock.start(0)
    clock.resume()  # not paused: nothing happens
    assert clock.due_time(10) == pytest.approx(101.0)
    t.now = 101.0
    clock.pause()
    t.now = 102.0
    clock.pause()  # second pause must not move the pause point
    t.now = 103.0
    clock.resume()
    assert clock.due_time(10) == pytest.approx(101.0 + 2.0)


def test_pause_before_start_does_nothing():
    clock, t = _clock()
    clock.pause()
    clock.resume()
    assert not clock.started


def test_restart_reanchors_and_clears_pause():
    clock, t = _clock(fps=10)
    clock.start(0)
    clock.pause()
    t.now = 105.0
    clock.start(50)  # e.g. after a seek
    assert clock.due_time(50) == pytest.approx(105.0)
    assert clock.lag(60) == pytest.approx(-1.0)


@pytest.mark.parametrize("fps", [0, -1])
def test_rejects_non_positive_fps(fps):
    with pytest.raises(ValueError):
        PlaybackClock(fps)
