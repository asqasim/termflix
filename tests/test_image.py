import numpy as np
import pytest
from PIL import Image

from termflix.image import (
    RenderMode,
    fit_to_terminal,
    frame_to_ascii,
    image_to_ascii,
    resize_frame,
    resize_image,
    target_size,
)

MODES = [RenderMode.ASCII, RenderMode.BRAILLE]
# (width, height): wide strip, wide, square, tall, very tall
SHAPES = [(2000, 10), (1920, 1080), (500, 500), (600, 900), (400, 1600)]


def _rows(text: str) -> int:
    return len(text.split("\n"))


@pytest.mark.parametrize("mode", MODES)
def test_very_wide_image_does_not_crash(mode):
    img = Image.new("RGB", (2000, 10), (200, 100, 50))
    resized = resize_image(img, 80, mode=mode)
    assert resized.size[1] >= 1
    assert _rows(image_to_ascii(resized, mode=mode)) >= 1


def test_braille_size_is_whole_cells():
    w, h = target_size(1920, 1080, 80, mode=RenderMode.BRAILLE)
    assert w == 160
    assert h % 4 == 0 and h >= 4


@pytest.mark.parametrize("mode", MODES)
def test_resize_image_and_frame_agree(mode):
    img = Image.new("RGB", (640, 360))
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    from_image = resize_image(img, 100, mode=mode).size
    from_frame = resize_frame(frame, 100, mode=mode).shape[1::-1]
    assert from_image == from_frame


def test_braille_is_not_stretched():
    # Braille dots are ~square, so pixel aspect ratio must match the source.
    w, h = target_size(1000, 500, 100, mode=RenderMode.BRAILLE)
    assert abs((h / w) - 0.5) < 0.03


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("term", [(80, 24), (200, 50), (40, 10), (120, 30)])
def test_fit_to_terminal_really_fits(monkeypatch, mode, shape, term):
    monkeypatch.setattr("termflix.compat.get_terminal_size", lambda: term)
    cols, lines = term
    img = Image.new("RGB", shape)

    width, height = fit_to_terminal(img, mode=mode)
    rendered = image_to_ascii(resize_image(img, width, mode=mode), mode=mode)

    assert width <= cols
    assert _rows(rendered) <= max(1, lines - 2)
    assert _rows(rendered) <= height


@pytest.mark.parametrize("mode", MODES)
def test_frame_to_ascii_row_and_column_counts(mode):
    frame = np.random.randint(0, 255, (360, 640, 3), dtype=np.uint8)
    resized = resize_frame(frame, 60, mode=mode)
    lines = frame_to_ascii(resized, mode=mode).split("\n")
    assert all(len(line) == 60 for line in lines)
