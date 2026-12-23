"""Synthetic-board tests for the screen recogniser (no live screen needed)."""
import os
import sys

import chess
import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from chess_overlay.recognizer import (Geometry, Recognizer, detect_bottom_color,
                                      fit_board_rect)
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


def _framed(img, border=14, pad=24, bg=(44, 40, 36)):
    """Paste a board screenshot into a dark page with a frame around it."""
    h, w = img.shape[:2]
    canvas = np.full((h + 2 * (border + pad), w + 2 * (border + pad), 3), bg,
                     np.uint8)
    x = y = border + pad
    # A slightly lighter wooden frame between the page and the board.
    cv2.rectangle(canvas, (x - border, y - border),
                  (x + w + border - 1, y + h + border - 1), (30, 60, 90), -1)
    canvas[y:y + h, x:x + w] = img
    return canvas, (x, y)


def _midgame():
    board = chess.Board()
    for san in ("e4", "e5", "Nf3", "Nc6", "Bb5", "a6", "Ba4", "Nf6", "O-O"):
        board.push_san(san)
    return board


def test_board_inside_a_border_and_margin_is_trimmed_and_recognised():
    img = render(_midgame())
    framed, (bx, by) = _framed(img)
    start_framed, _ = _framed(render(chess.Board()))
    rec = Recognizer(Geometry(0, 0, framed.shape[1], framed.shape[0]))
    rec.learn_from_start(start_framed)
    # The learned board rectangle trims the frame + page margin.
    fg = rec.board_geometry()
    assert abs(fg.x - bx) <= 2 and abs(fg.y - by) <= 2
    assert abs(fg.w - img.shape[1]) <= 3 and abs(fg.h - img.shape[0]) <= 3
    observed = rec.classify_image(framed)
    assert all(v is not OBS_UNKNOWN for v in observed.values())
    assert_board_recognised(observed, _midgame())

    # Moving a piece inside the same framed geometry is read correctly too.
    rec2 = Recognizer(Geometry(0, 0, framed.shape[1], framed.shape[0]))
    rec2.learn_from_start(start_framed)
    observed = rec2.classify_image(framed)
    assert all(v is not OBS_UNKNOWN for v in observed.values())
    assert_board_recognised(observed, _midgame())


def test_board_offset_by_a_whole_square_still_fits():
    """The repeating grid is ambiguous modulo one square; colours break the tie."""
    board = render(chess.Board())
    canvas = np.full((800, 800, 3), (42, 38, 34), np.uint8)
    cv2.putText(canvas, "Analysis   Moves   Review", (16, 52),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (210, 210, 210), 2)
    canvas[80:720, 80:720] = board
    x, y, w, h = fit_board_rect(canvas)
    assert abs(x - 80) <= 2 and abs(y - 80) <= 2
    assert abs(w - 640) <= 3 and abs(h - 640) <= 3
    rec = Recognizer(Geometry(0, 0, 800, 800))
    rec.learn_from_start(canvas)
    observed = rec.classify_image(canvas)
    assert all(v is not OBS_UNKNOWN for v in observed.values())
    assert_board_recognised(observed, chess.Board())


def test_detects_which_colour_is_at_the_bottom_of_the_start_position():
    upright = render(chess.Board(), flipped=False)
    flipped = render(chess.Board(), flipped=True)
    assert detect_bottom_color(upright) == chess.WHITE
    assert detect_bottom_color(flipped) == chess.BLACK
    framed, _ = _framed(upright)
    assert detect_bottom_color(framed) == chess.WHITE


def test_selection_highlight_and_legal_move_dots_are_not_read_as_pieces():
    rec = make_recognizer()
    board = chess.Board()
    img = render(board, highlight=(chess.B1,))       # selected knight square
    s = img.shape[0] // 8

    def centre(sq):
        file, rank = chess.square_file(sq), chess.square_rank(sq)
        return int((file + 0.5) * s), int((7 - rank + 0.5) * s)

    for sq in (chess.A3, chess.C3):                  # legal-move dots
        cv2.circle(img, centre(sq), int(s * 0.14), (70, 60, 45), -1, cv2.LINE_AA)
    observed = rec.classify_image(img)
    assert all(v is not OBS_UNKNOWN for v in observed.values())
    assert observed[chess.A3] is None and observed[chess.C3] is None
    assert observed[chess.B1] == chess.Piece(chess.KNIGHT, chess.WHITE)
    assert_board_recognised(observed, board)


def test_recognition_tolerates_a_few_pixels_of_board_drift():
    rec = make_recognizer()
    board = _midgame()
    img = render(board)
    shifted = cv2.warpAffine(
        img, np.float32([[1, 0, 4], [0, 1, 3]]), (640, 640),
        borderMode=cv2.BORDER_REPLICATE)
    observed = rec.classify_image(shifted)
    diff = [chess.square_name(sq) for sq in chess.SQUARES
            if observed[sq] is not OBS_UNKNOWN and observed[sq] != board.piece_at(sq)]
    assert diff == []


def test_save_and_load_keep_the_trimmed_board_rect(tmp_path):
    framed, (bx, by) = _framed(render(chess.Board()))
    rec = Recognizer(Geometry(0, 0, framed.shape[1], framed.shape[0]))
    rec.learn_from_start(framed)
    path = str(tmp_path / "framed")
    rec.save(path)
    loaded = Recognizer.load(path)
    assert loaded.board_rect == rec.board_rect
    observed = loaded.classify_image(framed)
    assert_board_recognised(observed, chess.Board())


def _busy_canvas(w, h):
    c = np.full((h, w, 3), (36, 32, 28), np.uint8)
    cv2.rectangle(c, (0, 0), (w, 44), (52, 46, 40), -1)
    cv2.putText(c, "Play  Watch  Learn  Tools", (14, 29),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (220, 220, 220), 1, cv2.LINE_AA)
    cv2.rectangle(c, (w - 300, 60), (w - 16, h - 16), (44, 40, 36), -1)
    for i in range(18):
        y = 86 + i * 28
        cv2.putText(c, f"{i + 1}. e4 e5 Nf3", (w - 286, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
        cv2.line(c, (w - 292, y + 8), (w - 30, y + 8), (64, 58, 52), 1)
    for i in range(10):
        cv2.rectangle(c, (16, 70 + i * 44), (210, 100 + i * 44), (46, 42, 38), -1)
        cv2.putText(c, f"Game {i + 1}", (24, 91 + i * 44),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (180, 180, 180), 1, cv2.LINE_AA)
    return c


def test_fit_finds_a_board_on_a_busy_loose_page():
    page = _busy_canvas(1920, 1080)
    board = render(chess.Board(), size=400)
    page[220:620, 640:1040] = board
    x, y, w, h = fit_board_rect(page)
    assert abs(x - 640) <= 3 and abs(y - 220) <= 3
    assert abs(w - 400) <= 3 and abs(h - 400) <= 3


def test_fit_finds_an_asymmetric_small_board_and_rejects_a_page_without_one():
    canvas = np.full((700, 900, 3), (40, 36, 32), np.uint8)
    canvas[10:410, 480:880] = render(chess.Board(), size=400)
    x, y, w, h = fit_board_rect(canvas)
    assert abs(x - 480) <= 3 and abs(y - 10) <= 3
    assert abs(w - 400) <= 3 and abs(h - 400) <= 3

    tiny = np.full((400, 400, 3), (40, 36, 32), np.uint8)
    tiny[100:300, 100:300] = render(chess.Board(), size=200)
    x, y, w, h = fit_board_rect(tiny)
    assert abs(x - 100) <= 3 and abs(y - 100) <= 3
    assert abs(w - 200) <= 3 and abs(h - 200) <= 3

    page = _busy_canvas(800, 600)
    assert fit_board_rect(page) == (0, 0, 800, 600)
