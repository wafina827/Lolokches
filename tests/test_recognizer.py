"""Synthetic-board tests for the screen recogniser (no live screen needed)."""
import os
import sys

import chess
import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from chess_overlay.recognizer import Geometry, Recognizer
from chess_overlay.tracker import OBS_UNKNOWN, infer
from synth import DARK, make_recognizer, render


def test_display_geometry_maps_physical_pixels_to_qt_logical_pixels():
    # Windows display scaling: capture is physical, the overlay is logical.
    rec = Recognizer(Geometry(300, 150, 960, 960), False, dpr=1.5)
    g = rec.display_geometry()
    assert (g.x, g.y, g.w, g.h) == (200, 100, 640, 640)


def test_save_and_load_keep_dpr(tmp_path):
    rec = Recognizer(Geometry(30, 60, 640, 640), False, dpr=1.25)
    rec.learn_from_start(render(chess.Board()))
    path = str(tmp_path / "scaled")
    rec.save(path)
    loaded = Recognizer.load(path)
    assert loaded.dpr == 1.25
    assert loaded.display_geometry().x == 24


def assert_board_recognised(observed, board):
    for sq in chess.SQUARES:
        want = board.piece_at(sq)
        got = observed[sq]
        if got is OBS_UNKNOWN:
            continue
        assert got == want, f"square {chess.square_name(sq)}: got {got}, want {want}"


def test_start_position_is_recognised_exactly():
    rec = make_recognizer()
    observed = rec.classify_image(render(chess.Board()))
    assert all(v is not OBS_UNKNOWN for v in observed.values())
    assert_board_recognised(observed, chess.Board())


def test_learned_theme_is_independent_of_board_colours_and_highlights():
    rec = make_recognizer()
    board = chess.Board()
    for mv in ("e2e4", "e7e5", "g1f3"):
        board.push_uci(mv)
    observed = rec.classify_image(render(board, highlight=(chess.E4, chess.E5)))
    diff = [chess.square_name(sq) for sq in chess.SQUARES
            if observed[sq] is not OBS_UNKNOWN and observed[sq] != board.piece_at(sq)]
    assert diff == []


def test_flipped_board_is_recognised():
    rec = make_recognizer(flipped=True)
    board = chess.Board()
    board.push_uci("d2d4")
    board.push_uci("d7d5")
    observed = rec.classify_image(render(board, flipped=True))
    assert_board_recognised(observed, board)


def test_classification_can_override_orientation():
    """Used to detect a board that flipped after calibration."""
    rec = make_recognizer(flipped=False)
    observed = rec.classify_image(render(chess.Board()), flipped=True)
    # Reading the start position upside down yields the rotated start position.
    start = chess.Board()
    for sq in chess.SQUARES:
        want = start.piece_at(chess.square(7 - chess.square_file(sq),
                                          7 - chess.square_rank(sq)))
        assert observed[sq] == want, chess.square_name(sq)
    assert rec.flipped is False          # the override must not stick



def test_full_pipeline_screen_to_move_inference():
    rec = make_recognizer()
    board = chess.Board()
    before = chess.Board()
    for uci in ("e2e4", "c7c5", "g1f3", "d7d6"):
        board.push_uci(uci)
        observed = rec.classify_image(render(board))
        result = infer(before, observed)
        assert result.move == chess.Move.from_uci(uci), f"{uci} -> {result}"
        before = board.copy()


def test_blanked_square_reads_as_empty_and_noise_reads_as_unknown():
    rec = make_recognizer()
    img = render(chess.Board())
    s = img.shape[0] // 8
    cv2.rectangle(img, (0, 7 * s), (s - 1, 8 * s - 1), DARK, -1)
    observed = rec.classify_image(img)
    assert observed[chess.A1] is None
    rng = np.random.default_rng(7)
    img[7 * s:8 * s, 0:s] = rng.integers(0, 256, (s, s, 3), dtype=np.uint8)
    observed = rec.classify_image(img)
    assert observed[chess.A1] is OBS_UNKNOWN


def test_save_and_load_roundtrip(tmp_path):
    rec = make_recognizer()
    path = str(tmp_path / "calib")
    rec.save(path)
    loaded = Recognizer.load(path)
    assert loaded.learned and loaded.flipped is False
    assert loaded.geometry.w == 640 and loaded.geometry.x == 0
    observed = loaded.classify_image(render(chess.Board()))
    assert_board_recognised(observed, chess.Board())
