"""Turn several screen frames into one trustworthy board position.

A single frame can catch a piece mid-animation, a board flip, a hover effect or
a window sliding over the board. Sync therefore captures a few settled frames,
reads each one in both orientations, and only accepts a position that most
frames agree on.
"""
from __future__ import annotations

from dataclasses import dataclass

import chess

from .capture import CaptureError
from .recognizer import Recognizer
from .tracker import (OBS_UNKNOWN, board_from_observed, orientation_score,
                      square_diff)

MAX_UNKNOWN = 2      # squares that may be unreadable in an accepted position
FLIP_MARGIN = 20     # score lead the other orientation needs to flip the board


@dataclass
class Reading:
    board: chess.Board
    flipped: bool
    score: int
    unknown: int
    diff: int = 0            # squares away from a reference board, when known

    @property
    def key(self) -> str:
        return self.board.fen()


def read_frame(rec: Recognizer, image, turn: bool,
               reference: chess.Board | None = None) -> list[Reading]:
    """Read one frame in both orientations without changing the calibration."""
    readings = []
    for flipped in (rec.flipped, not rec.flipped):
        observed = rec.classify_image(image, flipped=flipped)
        board = board_from_observed(observed, turn)
        score = orientation_score(board, observed, flipped)
        unknown = sum(1 for value in observed.values() if value == OBS_UNKNOWN)
        diff = square_diff(reference, observed) if reference is not None else 0
        if reference is not None:
            score -= 4 * diff
        readings.append(Reading(board, flipped, score, unknown, diff))
    return readings


def best_reading(readings: list[Reading],
                 prefer_flipped: bool | None = None) -> Reading:
    """Highest-scoring reading; ties (and near ties) keep the calibration."""
    best = max(readings, key=lambda r: (r.score, -r.unknown))
    if prefer_flipped is not None:
        same = [r for r in readings if r.flipped == prefer_flipped]
        if same:
            current = max(same, key=lambda r: (r.score, -r.unknown))
            if best.score <= current.score + FLIP_MARGIN:
                return current
    return best


def pick_frame_reading(readings: list[Reading], current_flipped: bool) -> Reading:
    return best_reading(readings, prefer_flipped=current_flipped)


def consensus(frame_readings: list[list[Reading]], current_flipped: bool,
              min_votes: int = 2) -> Reading:
    """The board most frames agree on, validated as a real position."""
    if not frame_readings:
        raise CaptureError("No board frames were captured — try again.")
    picks = [pick_frame_reading(readings, current_flipped)
             for readings in frame_readings]
    groups: dict[str, list[Reading]] = {}
    for reading in picks:
        groups.setdefault(reading.key, []).append(reading)

    key, group = max(groups.items(),
                     key=lambda item: (len(item[1]),
                                       best_reading(item[1], current_flipped).score))
    if len(group) < min_votes:
        raise CaptureError(
            "The board is still changing on screen — wait for the animation to "
            "finish, then press Sync again.")

    best = best_reading(group, prefer_flipped=current_flipped)
    if best.unknown > MAX_UNKNOWN:
        raise CaptureError(
            f"Couldn't read {best.unknown} squares — make sure the whole board is "
            "visible, not covered by another window, and no piece is being dragged.")
    if not best.board.is_valid():
        raise CaptureError(
            "The recognised position is not a legal chess position — check that "
            "the calibration box still covers only the board, or calibrate again.")
    for color in (chess.WHITE, chess.BLACK):
        if len(best.board.pieces(chess.KING, color)) != 1:
            raise CaptureError(
                "A king is missing from the recognised position — is the whole "
                "board inside the calibration box?")
    return best
