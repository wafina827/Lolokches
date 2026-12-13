"""Frame consensus + orientation choice used by Sync and startup."""
import chess
import pytest

from chess_overlay.capture import CaptureError
from chess_overlay.reader import (Reading, consensus, pick_frame_reading,
                                  read_frame)
from synth import make_recognizer, render


def reading(board, flipped=False, score=300, unknown=0, diff=0) -> Reading:
    return Reading(board, flipped, score, unknown, diff)


def _board(*sans):
    board = chess.Board()
    for san in sans:
        board.push_san(san)
    return board


def test_consensus_picks_the_board_most_frames_agree_on():
    settled = _board("e4", "e5", "Nf3")
    stale = _board("e4")
    frames = [[reading(settled)], [reading(settled)], [reading(settled)],
              [reading(stale)], [reading(stale)]]
    best = consensus(frames, False, min_votes=3)
    assert best.board.fen() == settled.fen()
    assert best.flipped is False


def test_consensus_rejects_a_board_that_never_settles():
    a, b = _board("e4"), _board("d4")
    frames = [[reading(a)], [reading(b)], [reading(a)], [reading(b)]]
    with pytest.raises(CaptureError, match="changing"):
        consensus(frames, False, min_votes=3)


def test_current_orientation_wins_near_ties_but_clear_evidence_flips():
    upright = _board("e4", "e5", "d4")
    rotated = _board("d4", "d5", "c4")
    near_tie = [reading(upright, False, 352), reading(rotated, True, 340)]
    assert pick_frame_reading(near_tie, False).flipped is False

    clear = [reading(upright, False, -40), reading(rotated, True, 352)]
    assert pick_frame_reading(clear, False).flipped is True


def test_consensus_rejects_unreadable_and_illegal_positions():
    board = chess.Board()
    with pytest.raises(CaptureError, match="Couldn't read 5 squares"):
        consensus([[reading(board, unknown=5)]], False, min_votes=1)

    empty = chess.Board("8/8/8/8/8/8/8/8 w - - 0 1")
    with pytest.raises(CaptureError, match="legal"):
        consensus([[reading(empty)]], False, min_votes=1)


def test_read_frame_keeps_calibration_and_scores_both_orientations():
    rec = make_recognizer()
    board = _board("e4", "e5", "Nf3", "Nc6", "Bb5")
    readings = read_frame(rec, render(board), chess.WHITE)

    assert rec.flipped is False                     # reading must not mutate it
    assert len(readings) == 2
    assert {r.flipped for r in readings} == {False, True}
    best = pick_frame_reading(readings, False)
    assert best.flipped is False
    assert best.board.fen().split()[0] == board.fen().split()[0]
    assert best.unknown == 0


def test_consensus_end_to_end_with_animation_frames():
    """Two mid-animation frames plus three settled ones -> settled position."""
    rec = make_recognizer()
    settled = _board("e4", "e5", "Nf3", "Nc6")
    stale = _board("e4", "e5")
    images = [render(stale), render(settled), render(settled),
              render(stale), render(settled)]
    frames = [read_frame(rec, image, chess.WHITE) for image in images]
    best = consensus(frames, rec.flipped, min_votes=3)
    assert best.board.fen().split()[0] == settled.fen().split()[0]


def test_consensus_accepts_a_flipped_board():
    rec = make_recognizer(flipped=False)
    board = _board("d4", "d5", "c4", "e6")
    readings = read_frame(rec, render(board, flipped=True), chess.WHITE)
    best = consensus([readings, readings, readings], rec.flipped, min_votes=3)
    assert best.flipped is True
    assert best.board.fen().split()[0] == board.fen().split()[0]


def test_consensus_ignores_a_frame_with_an_overlay_arrow_on_it():
    """If the arrow overlay leaks into one capture frame, Sync must drop it."""
    import cv2

    rec = make_recognizer()
    board = _board("e4", "e5", "Nf3", "Nc6", "Bb5", "a6")
    clean = render(board)
    dirty = clean.copy()
    cv2.arrowedLine(dirty, (60, 540), (540, 60), (80, 220, 80), 18,
                    tipLength=0.18)                      # big green arrow
    images = [clean, clean, dirty, clean, clean]
    frames = [read_frame(rec, image, chess.WHITE) for image in images]
    best = consensus(frames, rec.flipped, min_votes=3)
    assert best.board.fen().split()[0] == board.fen().split()[0]
