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
from .tracker import (OBS_UNKNOWN, board_from_observed, infer,
                      observed_from_board, orientation_score, square_diff)

# A committed position must be fully readable: an unknown square is treated as
# empty when the board is rebuilt, so allowing even one would silently delete a
# piece from the tracked position. The multi-frame consensus already tolerates
# a polluted frame; if every frame has an unreadable square, say so instead.
MAX_UNKNOWN = 0
FLIP_MARGIN = 20     # score lead the other orientation needs to flip the board
FLIP_ADVANTAGE = 12  # plausibility lead that justifies a runtime orientation flip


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


def readings_from_cells(rec: Recognizer, cells: dict, turn: bool,
                        reference: chess.Board | None = None) -> list[Reading]:
    """Score both orientations of one already-classified frame."""
    readings = []
    for flipped in (rec.flipped, not rec.flipped):
        observed = rec.observed_from_cells(cells, flipped)
        board = board_from_observed(observed, turn)
        score = orientation_score(board, observed, flipped)
        unknown = sum(1 for value in observed.values() if value == OBS_UNKNOWN)
        diff = square_diff(reference, observed) if reference is not None else 0
        if reference is not None:
            score -= 4 * diff
        readings.append(Reading(board, flipped, score, unknown, diff))
    return readings


def read_frame(rec: Recognizer, image, turn: bool,
               reference: chess.Board | None = None) -> list[Reading]:
    """Read one frame in both orientations without changing the calibration."""
    cells = rec.classify_cells(image)
    return readings_from_cells(rec, cells, turn, reference)


def consensus_from_cells(rec: Recognizer, cells_list: list, turn: bool,
                         reference: chess.Board | None = None,
                         min_votes: int | None = None) -> Reading:
    """Consensus over frames classified once, re-used for either side to move."""
    if min_votes is None:
        min_votes = max(2, (len(cells_list) + 1) // 2)
    frame_readings = [readings_from_cells(rec, cells, turn, reference)
                      for cells in cells_list]
    return consensus(frame_readings, rec.flipped, min_votes=min_votes)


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


def _turn_dependent_error(exc: Exception) -> bool:
    """Only a legality failure can be fixed by switching the side to move."""
    return "legal" in str(exc).lower()


def consensus_candidates(rec: Recognizer, cells_list: list, reference=None):
    """Consensus readings for White to move and Black to move.

    The recognised placement is the same either way; only the side to move (and
    therefore legality and castling/ep state) differs. Orientation selection is
    left untouched so the caller can decide before committing to a flip.
    Returns `({turn: Reading}, [errors])`.
    """
    readings, errors = {}, []
    for turn in (chess.WHITE, chess.BLACK):
        try:
            readings[turn] = consensus_from_cells(rec, cells_list, turn, reference)
        except CaptureError as exc:
            errors.append(exc)
            if not _turn_dependent_error(exc):
                raise
    return readings, errors


@dataclass
class Resolution:
    board: chess.Board
    flipped: bool


def resolve_board(rec: Recognizer, cells_list: list, reference=None,
                  ask_turn=None) -> Resolution | None:
    """Derive the current board and side to move from classified frames.

    * If a tracked `reference` position is given, a screen position reachable
      from it in one or two legal moves is replayed, which derives the side to
      move and castling/en-passant state exactly (no guessing, no dialog).
    * If only one side to move gives a legal position, that side is forced.
    * Otherwise `ask_turn(default_turn)` is called; without it (automatic
      resync) the result is ambiguous and None is returned rather than
      silently adopting a possibly wrong side to move.

    Never mutates `rec`; the caller commits `Resolution.flipped` after choosing.
    """
    readings, errors = consensus_candidates(rec, cells_list, reference)
    if not readings:
        raise errors[-1] if errors else CaptureError("Couldn't read the board.")
    if reference is not None:
        for turn in (reference.turn, not reference.turn):
            reading = readings.get(turn)
            if reading is None:
                continue
            observed = observed_from_board(reading.board)
            result = infer(reference, observed, max_diff=1, max_plies=2)
            if result.reason == "unchanged":
                return Resolution(reference.copy(), reading.flipped)
            if result:
                board = reference.copy()
                for move in result.moves:
                    board.push(move)
                return Resolution(board, reading.flipped)
    if len(readings) == 1:
        reading = next(iter(readings.values()))
        return Resolution(reading.board, reading.flipped)
    if ask_turn is None:
        return None
    default = reference.turn if reference is not None else chess.WHITE
    chosen = ask_turn(default)
    if chosen is None:
        return None
    reading = readings.get(chosen) or next(iter(readings.values()))
    return Resolution(reading.board, reading.flipped)


def flip_is_better(observed: dict, alt: dict, turn: bool, flipped: bool,
                   margin: int = FLIP_ADVANTAGE, max_unknown: int = 3) -> bool:
    """Should the frame be read with the opposite orientation from now on?

    Only a *clearly* more plausible reading may flip the calibration: reading
    the same pixels upside down must not win on a near tie, otherwise the
    player's side (auto mode) would flip back and forth mid-game.
    """
    unknown = sum(1 for value in alt.values() if value == OBS_UNKNOWN)
    if unknown > max_unknown:
        return False
    current = board_from_observed(observed, turn)
    alternative = board_from_observed(alt, turn)
    current_score = orientation_score(current, observed, flipped)
    alt_score = orientation_score(alternative, alt, not flipped)
    return alt_score > current_score + margin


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
