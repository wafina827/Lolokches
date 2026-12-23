"""Logical (Qt) <-> physical (screen capture) rectangle mapping tests."""
from chess_overlay.screens import (ScreenMap, logical_to_physical_rect,
                                   physical_to_logical_rect)


def test_scaled_primary_screen_converts_logical_to_physical_pixels():
    screens = [ScreenMap("\\\\.\\DISPLAY1", (0, 0, 1280, 720),
                         (0, 0, 1920, 1080), 1.5)]
    assert logical_to_physical_rect((100, 50, 640, 640), screens) == (
        150, 75, 960, 960)
    assert physical_to_logical_rect((150, 75, 960, 960), screens) == (
        100, 50, 640, 640)


def test_secondary_monitor_with_its_own_dpi_is_mapped_independently():
    screens = [
        ScreenMap("primary", (0, 0, 1920, 1080), (0, 0, 1920, 1080), 1.0),
        ScreenMap("secondary", (1920, 0, 1280, 720),
                  (1920, 0, 1920, 1080), 1.5),
    ]
    # A box near the middle of the secondary monitor.
    rect = (2000, 100, 300, 200)
    physical = logical_to_physical_rect(rect, screens)
    assert physical == (2040, 150, 450, 300)
    assert physical_to_logical_rect(physical, screens) == rect


def test_negative_origin_monitor_keeps_its_negative_coordinates():
    screens = [
        ScreenMap("primary", (0, 0, 1920, 1080), (0, 0, 1920, 1080), 1.0),
        ScreenMap("left", (-1280, 0, 1280, 720), (-1280, 0, 1280, 720), 1.0),
    ]
    assert logical_to_physical_rect((-1000, 100, 200, 200), screens) == (
        -1000, 100, 200, 200)
    assert physical_to_logical_rect((-1000, 100, 200, 200), screens) == (
        -1000, 100, 200, 200)


def test_screen_is_chosen_by_the_boxes_centre_not_its_top_left():
    screens = [
        ScreenMap("primary", (0, 0, 1920, 1080), (0, 0, 1920, 1080), 1.0),
        ScreenMap("secondary", (1920, 0, 1280, 720),
                  (1920, 0, 1920, 1080), 1.5),
    ]
    # Its centre lies on the secondary monitor, so the whole box is mapped
    # with the secondary's 1.5 scale rather than the top-left's primary scale.
    rect = (1800, 100, 400, 400)
    physical = logical_to_physical_rect(rect, screens)
    assert physical == (1740, 150, 600, 600)
