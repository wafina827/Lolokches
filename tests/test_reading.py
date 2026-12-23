"""Frame consensus + orientation choice used by Sync and startup."""
import chess
import pytest

from chess_overlay.capture import CaptureError
from chess_overlay.reader import (Reading, consensus, flip_is_better,
                                  pick_frame_reading, read_frame, resolve_board)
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


def test_consensus_refuses_to_drop_an_unreadable_piece_square():
    """One unreadable square must not silently become an empty square."""
    rec = make_recognizer()
    cells = rec.classify_cells(render(chess.Board()))
    from chess_overlay.recognizer import _screen_row_col
    from chess_overlay.tracker import OBS_UNKNOWN
    row, col = _screen_row_col(chess.A2, rec.flipped)
    cells[(row, col)] = OBS_UNKNOWN

    with pytest.raises(CaptureError, match="Couldn't read 1 squares"):
        resolve_board(rec, [cells, cells, cells], chess.Board(),
                      ask_turn=lambda default: chess.WHITE)
    with pytest.raises(CaptureError, match="Couldn't read 1 squares"):
        resolve_board(rec, [cells, cells, cells], None,
                      ask_turn=lambda default: chess.WHITE)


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


def test_flip_is_better_only_when_the_other_reading_is_clearly_right():
    rec = make_recognizer(flipped=False)
    board = _board("e4", "e5", "Nf3", "Nc6", "Bb5", "a6")

    upright = rec.classify_image(render(board, flipped=False))
    upright_flipped = rec.classify_image(render(board, flipped=False),
                                         flipped=True)
    assert not flip_is_better(upright, upright_flipped, chess.WHITE, False)

    flipped_image = render(board, flipped=True)
    wrong = rec.classify_image(flipped_image, flipped=False)
    right = rec.classify_image(flipped_image, flipped=True)
    assert flip_is_better(wrong, right, chess.WHITE, False)


def test_flip_detected_even_on_the_symmetric_start_position():
    """This is the Black case: the site flips before the first move."""
    rec = make_recognizer(flipped=False)
    image = render(chess.Board(), flipped=True)
    wrong = rec.classify_image(image, flipped=False)
    right = rec.classify_image(image, flipped=True)
    assert flip_is_better(wrong, right, chess.WHITE, False)


def _cells(rec, board, flipped=False, frames=3):
    image = render(board, flipped=flipped)
    return [rec.classify_cells(image) for _ in range(frames)]


def test_resolve_replays_screen_moves_from_the_reference_without_asking():
    rec = make_recognizer()
    reference = _board("e4")                  # Black to move
    screen = _board("e4", "e5", "Nf3")        # two plies later: Black to move
    asked = []
    res = resolve_board(rec, _cells(rec, screen), reference,
                        ask_turn=lambda default: asked.append(default))
    assert asked == []
    assert res.board.fen().split()[0] == screen.fen().split()[0]
    assert res.board.turn == chess.BLACK
    assert res.flipped is False
    assert rec.flipped is False


def test_resolve_keeps_the_reference_when_the_screen_is_unchanged():
    rec = make_recognizer()
    reference = _board("d4", "d5")
    res = resolve_board(rec, _cells(rec, reference), reference)
    assert res.board.fen() == reference.fen()
    assert res.flipped is False


def test_resolve_recognises_a_flipped_board_without_mutating_calibration():
    rec = make_recognizer(flipped=False)
    reference = _board("e4", "e5")            # White to move
    screen = _board("e4", "e5", "Nf3")        # Black to move, board flipped
    res = resolve_board(rec, _cells(rec, screen, flipped=True), reference)
    assert res.board.fen().split()[0] == screen.fen().split()[0]
    assert res.board.turn == chess.BLACK
    assert res.flipped is True
    assert rec.flipped is False               # caller applies the flip


def test_resolve_asks_whose_turn_when_no_reference_explains_the_position():
    rec = make_recognizer()
    frames = _cells(rec, chess.Board())
    defaults, picks = [], []

    def ask(default):
        defaults.append(default)
        return picks[0]

    picks.append(chess.BLACK)
    res = resolve_board(rec, frames, None, ask_turn=ask)
    assert defaults == [chess.WHITE]
    assert res.board.turn == chess.BLACK
    assert res.board.fen().split()[0] == chess.Board().fen().split()[0]


def test_resolve_never_guesses_an_ambiguous_turn_without_a_dialog():
    rec = make_recognizer()
    reference = _board("e4")                  # Black to move
    distant = _board("e4", "e5", "Nf3", "Nc6", "Bb5", "a6")   # > 2 plies away
    frames = _cells(rec, distant)
    assert resolve_board(rec, frames, reference) is None

    seen = []
    res = resolve_board(rec, frames, reference,
                        ask_turn=lambda default: seen.append(default) or chess.WHITE)
    assert seen == [chess.BLACK]              # dialog defaults to tracked side
    assert res.board.turn == chess.WHITE
    assert res.board.fen().split()[0] == distant.fen().split()[0]


def test_resolve_takes_a_forced_side_to_move_when_the_other_is_illegal():
    rec = make_recognizer()
    mate = chess.Board()
    for san in ("f3", "e5", "g4", "Qh4#"):
        mate.push_san(san)                    # Fool's mate: White to move, checkmated
    asked = []
    res = resolve_board(rec, _cells(rec, mate), None,
                        ask_turn=lambda default: asked.append(default))
    assert asked == []
    assert res.board.turn == chess.WHITE
    assert res.board.fen().split()[0] == mate.fen().split()[0]

    other = chess.Board()
    for san in ("e4", "e5", "Qh5", "Nc6", "Bc4", "Nf6", "Qxf7#"):
        other.push_san(san)                   # Scholar's mate: Black to move
    res = resolve_board(rec, _cells(rec, other), None,
                        ask_turn=lambda default: asked.append(default))
    assert asked == []
    assert res.board.turn == chess.BLACK
    assert res.board.fen().split()[0] == other.fen().split()[0]
