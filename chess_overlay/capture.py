"""Screen capture helpers: region validation, blank detection, frame settling.

Screen readers fail in predictable ways: the calibrated rectangle drifts off a
monitor, the display is locked (black frames), or a piece is still animating
when the frame is taken. These helpers turn those cases into one clear
`CaptureError` instead of a silently misread board.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import cv2
import numpy as np

SETTLE_DIFF = 1.0       # mean grey difference between frames that counts as "still"
BLANK_STD = 4.0         # grey standard deviation below this => blank screen


class CaptureError(RuntimeError):
    """The screen cannot currently produce a trustworthy board image."""


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    w: int
    h: int


def virtual_bounds() -> tuple[int, int, int, int]:
    """Rectangle covering every monitor (may start at negative coordinates)."""
    import mss
    with mss.mss() as sct:
        monitor = sct.monitors[0]
    return (int(monitor["left"]), int(monitor["top"]),
            int(monitor["width"]), int(monitor["height"]))


def validate_region(x: int, y: int, w: int, h: int,
                    bounds: tuple[int, int, int, int]) -> Region:
    """Reject regions that cannot be captured truthfully.

    mss silently clips regions that stick out of the desktop, which would shift
    every square of the board. Better to say so than to read garbage.
    """
    bx, by, bw, bh = bounds
    if w < 16 or h < 16:
        raise CaptureError(
            "The calibrated board is too small to read — calibrate again around "
            "the whole board.")
    if x < bx or y < by or x + w > bx + bw or y + h > by + bh:
        raise CaptureError(
            "The calibrated board is partly off-screen — move the board fully "
            "onto a screen, or calibrate again.")
    return Region(int(x), int(y), int(w), int(h))


def grab_screen(x: int, y: int, w: int, h: int) -> np.ndarray:
    """Grab a screen region as BGR uint8, or raise `CaptureError`."""
    import mss
    try:
        with mss.mss() as sct:
            monitor = sct.monitors[0]
            region = validate_region(
                x, y, w, h,
                (monitor["left"], monitor["top"], monitor["width"], monitor["height"]))
            shot = sct.grab({"left": region.x, "top": region.y,
                             "width": region.w, "height": region.h})
            frame = np.asarray(shot)
    except CaptureError:
        raise
    except Exception as exc:                   # display change, secure desktop, ...
        raise CaptureError(f"Screen capture failed: {exc}") from exc
    if frame.ndim != 3 or frame.shape[2] < 3:
        raise CaptureError("Screen capture returned an unexpected image.")
    return frame[:, :, :3].copy()


def is_blank(image: np.ndarray | None, threshold: float = BLANK_STD) -> bool:
    """A black/blank capture (screen locked, display off, board covered)."""
    if image is None or image.size == 0:
        return True
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(gray.std()) < threshold


def frame_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute grey difference between two frames (0 = identical)."""
    if a is None or b is None:
        return 255.0
    if a.shape != b.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]))
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.int16)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.int16)
    return float(np.mean(np.abs(ga - gb)))


def capture_settled(capture, want: int = 5, minimum: int = 3,
                    timeout: float = 2.0, interval: float = 0.08) -> list:
    """Grab repeatedly until the image stops changing (animations finished).

    Returns `minimum..want` frames that are all close to the last one. Raises
    `CaptureError` when the screen is black or the board never settles.
    """
    started = time.monotonic()
    previous = None
    stable: list = []
    blank_seen = False
    while time.monotonic() - started < timeout:
        image = capture()
        if is_blank(image):
            blank_seen = True
            previous = None
            stable = []
        elif previous is not None and frame_distance(previous, image) <= SETTLE_DIFF:
            stable.append(image)
            if len(stable) >= want:
                return stable[:want]
        else:
            stable = [image]
        previous = image
        time.sleep(interval)
    if blank_seen and not stable:
        raise CaptureError(
            "The captured screen is black — the board may be covered, the screen "
            "locked, or the display sleeping.")
    if len(stable) >= minimum:
        return stable
    raise CaptureError(
        "The board is still changing on screen — wait for the piece/board "
        "animation to finish, then try again.")
