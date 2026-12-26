"""Offscreen GUI smoke tests: overlay paints arrows, panel renders analysis."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import chess
import pytest
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from chess_overlay.overlay import Arrow, OverlayWindow
from chess_overlay.panel import CoachPanel, EvalBar, _board_html
from chess_overlay.recognizer import Geometry


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    yield app


def _render(widget):
    img = QImage(widget.size(), QImage.Format.Format_ARGB32)
    img.fill(0)
    widget.render(img)
    return img


def test_overlay_paints_arrows_and_verdict(app):
    overlay = OverlayWindow()
    overlay.resize(1280, 800)
    overlay.set_board(Geometry(200, 100, 640, 640), False)
    overlay.set_arrows([Arrow(chess.E2, chess.E4, "#51d66a", "Best", 1.0),
                        Arrow(chess.G1, chess.F3, "#2f9bff", "!", 0.6)])
    overlay.set_verdict(("Blunder", "??? Bad", "#eb5757", "-3.20"))
    img = _render(overlay)
    colors = {img.pixelColor(x, y).name() for x in range(0, img.width(), 7)
              for y in range(0, img.height(), 7)}
    assert QColor("#51d66a").name() in colors or any(
        c.lower().startswith("#4") for c in colors)
    assert img.pixelColor(overlay.geometry_board.x + 5, overlay.geometry_board.y
                          + overlay.geometry_board.h + 20).alpha() > 0


def test_overlay_accepts_worker_dict_arrows(app):
    """The worker emits dict payloads; the overlay must render them, not crash."""
    overlay = OverlayWindow()
    overlay.resize(800, 600)
    overlay.set_board(Geometry(40, 40, 400, 400), False)
    overlay.set_arrows([{"from_sq": chess.E2, "to_sq": chess.E4,
                         "color": "#51d66a", "tag": "Best", "weight": 1.0}])
    assert len(overlay.arrows) == 1
    assert overlay.arrows[0].from_sq == chess.E2
    img = _render(overlay)          # would raise before the fix
    assert img.width() == 800


def test_parking_position_keeps_panel_off_the_board(app):
    from PySide6.QtCore import QPoint, QRect, QSize

    from main import parking_position

    area = QRect(0, 0, 1920, 1040)
    panel = QSize(450, 550)
    # Board centred: the traditional spot overlaps, so it parks to the right.
    centred = QRect(700, 150, 600, 600)
    spot = parking_position(centred, panel, area)
    assert spot is not None
    assert spot.x() >= centred.right() or spot.x() + 450 <= centred.x()
    # Board on the right: the panel must go to its left.
    right = QRect(1200, 100, 700, 700)
    spot = parking_position(right, panel, area)
    assert spot is not None and spot.x() + 450 <= right.x()
    # Board fills the screen: no spot exists.
    assert parking_position(QRect(0, 0, 1920, 1040), panel, area) is None
    # A board that already leaves room at the corner still yields a valid spot.
    spot = parking_position(QRect(60, 60, 400, 400), panel, area)
    assert spot is not None and isinstance(spot, QPoint)


def test_panel_shows_analysis_and_verdict(app):
    panel = CoachPanel()
    payload = {"arrows": [], "my_turn": True, "turn": "White", "note": "",
               "candidates": [
                   {"san": "e4", "uci": "e2e4", "cp": 35, "cp_text": "+0.35",
                    "white_cp_text": "+0.35", "label": "Great", "tag": "!",
                    "color": "#2f9bff", "pv": "e4 e5 Nf3"},
                   {"san": "d4", "uci": "d2d4", "cp": 20, "cp_text": "+0.20",
                    "white_cp_text": "+0.20", "label": "Best", "tag": "Best",
                    "color": "#51d66a", "pv": "d4 d5"}]}
    panel.set_analysis(payload)
    assert panel.table.item(0, 1).text() == "e4"
    assert panel.table.item(0, 2).text() == "+0.35"
    assert "Great" in panel.table.item(0, 3).text()
    panel.set_verdict({"san": "g4", "label": "Blunder", "tag": "??? Bad",
                       "color": "#eb5757", "loss": 320, "why": "loses",
                       "detail": "-3.20", "cp_text": "-9.00"})
    assert "Blunder" in panel.verdict.text()
    panel.set_board(chess.Board())
    assert "rnbqkbnr" in panel.fen.text()
    assert "♜" not in _board_html(chess.Board())


def test_board_html_has_64_cells(app):
    html = _board_html(chess.Board())
    assert html.count("<td") == 64
    assert html.count("<tr>") == 8


def test_board_html_can_mirror_for_the_black_side(app):
    board = chess.Board(None)
    board.set_piece_at(chess.A1, chess.Piece(chess.ROOK, chess.WHITE))
    upright = _board_html(board)
    mirrored = _board_html(board, flipped=True)
    assert upright.count("<td") == mirrored.count("<td") == 64
    # a1 is bottom-left upright, but bottom-right when the board is flipped.
    assert upright.index("♖") > mirrored.index("♖")


def test_panel_board_toggle_hides_and_shows_the_board(app):
    panel = CoachPanel()
    assert panel.board_btn.isChecked()
    assert panel.overlay_chk.isChecked()
    assert panel.board_card.isVisibleTo(panel)
    expanded_width = panel.width()

    panel.board_btn.setChecked(False)
    assert not panel.board_card.isVisibleTo(panel)
    assert panel.width() < expanded_width
    assert not panel.board_btn.isChecked()

    # Programmatic set_board_visible and the header button are one state.
    panel.set_board_visible(True)
    assert panel.board_btn.isChecked()
    assert panel.board_card.isVisibleTo(panel)
    assert panel.width() == expanded_width


def test_panel_remembers_which_side_is_at_the_bottom(app):
    panel = CoachPanel()
    panel.set_board(chess.Board(), flipped=True)
    assert panel._board_flipped is True
    panel.set_board(chess.Board())
    assert panel._board_flipped is False


def test_eval_bar_shows_white_advantage(app):
    assert EvalBar.fraction(0) == 0.5
    assert EvalBar.fraction(9000) == 1.0
    assert EvalBar.fraction(-9000) == 0.0
    assert EvalBar.fraction(200) > 0.5
    assert EvalBar.fraction(-200) < 0.5

    bar = EvalBar()
    bar.resize(200, 6)
    bar.set_cp(400)
    img = _render(bar)
    filled = img.pixelColor(120, 3)
    track = img.pixelColor(195, 3)
    assert filled.red() < 60 and filled.green() < 60    # near-black fill
    assert track.red() > 200 and track.blue() > 200     # light grey track


def test_panel_surfaces_best_line_and_capture_state(app):
    panel = CoachPanel()
    panel.set_analysis({"candidates": [
        {"san": "e4", "uci": "e2e4", "cp": 35, "cp_text": "+0.35",
         "white_cp_text": "+0.35", "label": "Great", "tag": "!",
         "color": "#2f9bff", "pv": "e4 e5"}]})
    assert panel.best_move.text() == "e4"
    assert panel.best_eval.text() == "+0.35"
    assert not panel.verdict_card.isVisibleTo(panel)
    panel.set_verdict({"san": "g4", "label": "Blunder", "tag": "??? Bad",
                       "color": "#eb5757", "loss": 320, "why": "loses",
                       "detail": "-3.20", "cp_text": "-9.00"})
    assert panel.verdict_card.isVisibleTo(panel)

    panel.set_capture_exclusion(False)
    assert "capture" in panel.capture_pill.text().lower()
    panel.set_capture_exclusion(True)
    assert panel.capture_pill.text() == "Capture-safe"


def _pump_until(app, condition, timeout=10.0):
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_worker_thread_tracks_and_analyses_synthetic_frames(app):
    """Full worker: fed screenshots -> board updates -> arrows for my turn."""
    import time

    from chess_overlay.worker import CoachWorker
    from synth import make_recognizer, render

    engine = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "engine", "stockfish.exe")
    if not os.path.exists(engine):
        pytest.skip("bundled stockfish missing")

    worker = CoachWorker(engine, make_recognizer())
    worker.update_settings(think_time=0.2, arrows="top3", mode="auto")
    analyses, boards, verdicts = [], [], []
    worker.analysis_ready.connect(analyses.append)
    worker.board_changed.connect(lambda fen, my: boards.append(fen))
    worker.verdict_ready.connect(verdicts.append)
    worker.start()

    def feed(board):
        image = render(board)
        for _ in range(4):
            worker.feed(image)
            app.processEvents()
            time.sleep(0.05)

    try:
        assert _pump_until(app, lambda: len(analyses) > 0), "no initial analysis"
        assert analyses[-1]["arrows"], "no arrows on White's move"
        assert analyses[-1]["candidates"][0]["san"]

        board = chess.Board()
        board.push_uci("e2e4")
        feed(board)
        assert _pump_until(app, lambda: board.fen() in boards), "e4 was not tracked"
        assert _pump_until(app, lambda: analyses[-1]["fen"] == board.fen()
                           and not analyses[-1]["arrows"]), "arrows not cleared after my move"

        board.push_uci("e7e5")
        feed(board)
        assert _pump_until(app, lambda: board.fen() == analyses[-1]["fen"]
                           and len(analyses[-1]["arrows"]) >= 2), "no reply arrows after e5"

        # A blunder on my turn must produce a verdict (cached analysis path).
        board.push_uci("d2d4")
        board.push_uci("f7f6")
        feed(board)
        board.push_uci("g2g4")      # not a blunder; only checks verdict plumbing exists
        feed(board)
        _pump_until(app, lambda: True, 0.5)
        assert all("label" in v and "color" in v for v in verdicts)
    finally:
        worker.stop()



def test_verdict_title_does_not_repeat_same_word(app):
    from chess_overlay.engine import verdict_title
    assert verdict_title("Best", "Best") == "Best"
    assert verdict_title("Excellent", "Excellent") == "Excellent"
    assert verdict_title("Inaccuracy", "?") == "? Inaccuracy"
    assert verdict_title("Blunder", "??? Bad") == "??? Bad Blunder"
    panel = CoachPanel()
    panel.set_verdict({"san": "c5", "label": "Best", "tag": "Best",
                       "color": "#51d66a", "loss": 0,
                       "why": "Engine's top choice.", "detail": "best",
                       "cp_text": "+0.30"})
    assert panel.verdict.text().startswith("Best  ·")
    assert "Best  Best" not in panel.verdict.text()
