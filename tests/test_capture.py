"""Capture hardening: region checks, blank frames, settling, animations."""
import numpy as np
import pytest

from chess_overlay.capture import (CaptureError, capture_settled, frame_distance,
                                   is_blank, validate_region)


def _checker(size=200, cell=20):
    img = np.zeros((size, size, 3), np.uint8)
    for y in range(0, size, cell):
        for x in range(0, size, cell):
            if (x // cell + y // cell) % 2:
                img[y:y + cell, x:x + cell] = 220
    return img


def test_off_screen_and_tiny_regions_are_rejected():
    bounds = (0, 0, 1920, 1080)
    with pytest.raises(CaptureError, match="off-screen"):
        validate_region(1800, 100, 600, 600, bounds)
    with pytest.raises(CaptureError, match="off-screen"):
        validate_region(-20, 100, 600, 600, bounds)
    with pytest.raises(CaptureError, match="too small"):
        validate_region(100, 100, 8, 600, bounds)
    region = validate_region(100, 100, 600, 600, bounds)
    assert (region.x, region.y, region.w, region.h) == (100, 100, 600, 600)


def test_negative_monitor_origins_are_supported():
    # A secondary monitor left of the primary has negative coordinates.
    bounds = (-1920, 0, 3840, 1080)
    assert validate_region(-1800, 100, 600, 600, bounds).x == -1800


def test_blank_detection():
    assert is_blank(np.zeros((200, 200, 3), np.uint8))
    assert is_blank(None)
    assert not is_blank(_checker())


def test_frame_distance_flags_changes():
    a = _checker()
    b = a.copy()
    assert frame_distance(a, b) == 0.0
    c = a.copy()
    c[:60, :60] = 255
    assert frame_distance(a, c) > 1.0


def test_capture_settled_waits_out_animation():
    a = _checker()
    changed = a.copy()
    changed[:60, :60] = 255
    frames = iter([a, changed, a, a, a, a, a])
    out = capture_settled(lambda: next(frames, a), want=4, minimum=3,
                          timeout=0.5, interval=0)
    assert len(out) == 4
    assert all(frame_distance(out[0], frame) <= 1.0 for frame in out)


def test_capture_settled_reports_black_screen():
    black = np.zeros((100, 100, 3), np.uint8)
    with pytest.raises(CaptureError, match="black"):
        capture_settled(lambda: black, want=3, minimum=2,
                        timeout=0.15, interval=0)


def test_capture_settled_reports_unstable_board():
    a = _checker()
    b = a.copy()
    b[:60, :60] = 255

    def flip():
        yield a
        while True:
            yield b
            yield a

    frames = flip()
    with pytest.raises(CaptureError, match="changing"):
        capture_settled(lambda: next(frames), want=3, minimum=2,
                        timeout=0.2, interval=0)


def test_capture_settled_passes_on_capture_errors():
    def fails():
        raise CaptureError("The calibrated board is partly off-screen")

    with pytest.raises(CaptureError, match="off-screen"):
        capture_settled(fails, want=3, minimum=2, timeout=0.2, interval=0)
