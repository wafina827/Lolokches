"""Headless end-to-end test: pixels -> recognised board -> tracked game -> analysis -> arrows."""
import os
import sys

import chess
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from chess_overlay.engine import Engine, LABEL_STYLE
from chess_overlay.overlay import Arrow, arrow_path
from chess_overlay.recognizer import Geometry
from chess_overlay.tracker import infer
from chess_overlay.worker import CoachWorker
from synth import make_recognizer, render

ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "engine", "stockfish.exe")


def test_screen_to_game_tracking_through_a_real_opening():
    rec = make_recognizer()
    board = chess.Board()
    for uci in ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "g8f6", "e1g1"):
        before = board.copy()
        board.push_uci(uci)
        observed = rec.classify_image(render(board))
        result = infer(before, observed)
        assert result.move == chess.Move.from_uci(uci), f"{uci} -> {result}"


@pytest.mark.skipif(not os.path.exists(ENGINE), reason="bundled stockfish missing")
def test_engine_payload_feeds_arrow_geometry():
    rec = make_recognizer()
    board = chess.Board()
    board.push_uci("e2e4")
    board.push_uci("e7e5")
    eng = Engine(ENGINE)
    try:
        cands = eng.analyse(board, multipv=4, time_limit=0.4)
        labelled = eng.label_candidates(board, cands)
        rows = []
        for cand, label, _loss in labelled:
            tag, color = LABEL_STYLE[label]
            rows.append({"uci": cand.move.uci(), "tag": tag, "color": color})
        assert len(rows) >= 2
        assert rows[0]["tag"] in ("Best", "!", "!!")

        geom = Geometry(100, 200, 640, 640)
        for row in rows:
            arrow = Arrow(chess.parse_square(row["uci"][:2]),
                          chess.parse_square(row["uci"][2:4]),
                          row["color"], row["tag"])
            points = arrow_path(geom, False, arrow.from_sq, arrow.to_sq)
            assert 2 <= len(points) <= 3
            for pt in points:
                assert geom.x - geom.w <= pt.x() <= geom.x + 2 * geom.w
                assert geom.y - geom.h <= pt.y() <= geom.y + 2 * geom.h
    finally:
        eng.close()


def test_arrow_geometry_is_inside_the_board_and_knights_elbow():
    geom = Geometry(50, 60, 800, 800)
    for frm in chess.SQUARES:
        for to in chess.SQUARES:
            if frm == to:
                continue
            points = arrow_path(geom, False, frm, to)
            assert all(geom.x <= p.x() <= geom.x + geom.w for p in points)
            assert all(geom.y <= p.y() <= geom.y + geom.h for p in points)
            df = abs(chess.square_file(frm) - chess.square_file(to))
            dr = abs(chess.square_rank(frm) - chess.square_rank(to))
            if (df, dr) in ((1, 2), (2, 1)):
                assert len(points) == 3
            else:
                assert len(points) == 2


def test_arrow_geometry_respects_a_flipped_board():
    """Regression: arrows used to be drawn mirrored when Black was at bottom."""
    geom = Geometry(100, 100, 640, 640)
    for frm, to in ((chess.E7, chess.E5), (chess.B8, chess.C6),
                    (chess.D7, chess.D5), (chess.G8, chess.F6)):
        upright = arrow_path(geom, False, frm, to)
        flipped = arrow_path(geom, True, frm, to)
        fx, fy = geom.center(chess.square_file(frm), chess.square_rank(frm),
                             flipped=True)
        ux, uy = geom.center(chess.square_file(frm), chess.square_rank(frm),
                             flipped=False)
        assert abs(flipped[0].x() - fx) < geom.square_w
        assert abs(flipped[0].y() - fy) < geom.square_h
        assert abs(upright[0].x() - ux) < geom.square_w
        assert abs(upright[0].y() - uy) < geom.square_h
        assert (flipped[0].x() - fx) ** 2 + (flipped[0].y() - fy) ** 2 < \
               (upright[0].x() - fx) ** 2 + (upright[0].y() - fy) ** 2


def test_worker_judges_and_tracks_without_display():
    """The worker's logic must hold up outside the GUI thread."""
    rec = make_recognizer()
    board = chess.Board("rnbqkbnr/pppp1ppp/8/4p3/8/5P2/PPPPP1PP/RNBQKBNR w KQkq - 0 2")
    if not os.path.exists(ENGINE):
        pytest.skip("bundled stockfish missing")
    worker = CoachWorker(ENGINE, rec)
    eng = Engine(ENGINE)
    try:
        worker.engine = eng
        before = board.copy()
        worker.board = board
        verdict = worker._judge(before, chess.Move.from_uci("g2g4"), "g4")
        assert verdict is not None
        assert verdict["label"] in ("Blunder", "Mistake")
        assert verdict["loss"] > 100
        assert verdict["color"].startswith("#")
    finally:
        eng.close()


def test_worker_judges_a_black_blunder_from_black_perspective():
    """Verdicts must work when the user is Black, not just for White moves."""
    if not os.path.exists(ENGINE):
        pytest.skip("bundled stockfish missing")
    board = chess.Board()
    for san in ("e4", "e5", "Qh5", "Nc6", "Bc4"):
        board.push_san(san)                    # Black to move
    worker = CoachWorker(ENGINE, make_recognizer(flipped=True))
    worker.update_settings(mode="auto", think_time=0.2)
    eng = Engine(ENGINE)
    try:
        worker.engine = eng
        worker.board = board.copy()
        assert worker.my_color() == chess.BLACK
        verdict = worker._judge(board.copy(), chess.Move.from_uci("g8f6"), "Nf6")
        assert verdict is not None
        assert verdict["label"] == "Blunder"     # ...Nf6 allows Qxf7#
        assert verdict["loss"] >= 100
    finally:
        eng.close()
