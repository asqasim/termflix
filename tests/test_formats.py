from pathlib import Path

import pytest

from termflix.formats import (
    IMAGE_EXTS,
    SUPPORTED_EXTS,
    VIDEO_EXTS,
    is_image,
    is_supported,
    is_video,
)


def test_image_and_video_extensions_do_not_overlap():
    assert IMAGE_EXTS.isdisjoint(VIDEO_EXTS)
    assert SUPPORTED_EXTS == IMAGE_EXTS | VIDEO_EXTS


@pytest.mark.parametrize("name", ["a.png", "a.JPG", "dir/a.webp", Path("x.gif")])
def test_is_image(name):
    assert is_image(name)
    assert not is_video(name)
    assert is_supported(name)


@pytest.mark.parametrize("name", ["a.mp4", "a.MKV", "dir/a.webm", Path("x.mov")])
def test_is_video(name):
    assert is_video(name)
    assert not is_image(name)
    assert is_supported(name)


@pytest.mark.parametrize("name", ["a.txt", "noext", "archive.tar.gz", ".png"])
def test_unsupported(name):
    assert not is_supported(name)
