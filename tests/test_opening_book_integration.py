"""Opening book: end-to-end tests beyond the existing suite.

Covers openings.py (all 10 lines, tie-break), worker book/engine paths,
_history tracking, panel dropdown + settings + status label, and a King's
Gambit integration game that exits the book.
"""
import os
import sys
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import chess
import pytest
from PySide6.QtWidgets import QApplication

from chess_overlay.engine import Engine
from chess_overlay.openings import (OPENINGS, find_opening, is_in_book,
                                    next_book_move)
from chess_overlay.panel import CoachPanel
from chess_overlay.worker import CoachWorker
from synth import make_recognizer

ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "engine", "stockfish.exe")

HAS_STOCKFISH = os.path.exists(ENGINE)

BUKU_ARROW = {
    "from_sq": chess.parse_square("f2"),
    "to_sq": chess.parse_square("f4"),
    "color": "#fbbf24",
    "tag": "BUKU",
    "weight": 1.0,
}


def _opening(name_id: str):
    return next(o for o in OPENINGS if o.name_id == name_id)


def _capture(worker):
    captured = []
    worker.analysis_ready.connect(captured.append)
    return captured


def make_worker(opening=None, mode="both"):
    worker = CoachWorker(ENGINE, make_recognizer())
    worker.reset_board(chess.Board())
    worker.update_settings(mode=mode, opening=opening)
    return worker


# ---------- openings.py ----------

@pytest.mark.parametrize("name_id,first_move", [
    ("gambit_ratu", "d2d4"),
    ("gambit_raja", "e2e4"),
    ("sisilia", "e2e4"),
    ("pertahanan_prancis", "e2e4"),
    ("pertahanan_caro_kann", "e2e4"),
    ("pembukaan_inggris", "c2c4"),
    ("ruy_lopez", "e2e4"),
    ("italia", "e2e4"),
    ("skandinavia", "e2e4"),
    ("belanda", "d2d4"),
])
def test_find_opening_returns_each_opening(name_id, first_move):
    opening = _opening(name_id)
    result = find_opening(opening.moves_uci)
    assert result is opening
    # A single opening move is also a prefix of its own line.
    assert find_opening([first_move]) is not None


def test_find_opening_returns_none_for_diverged_sequence():
    # g1f3 is not the third move of any book that starts e2e4 e7e5 f2f4-ish;
    # e2e4 e7e5 g1f3 matches nothing past the shared 2-move prefix because no
    # book line is exactly e2e4 e7e5 g1f3 as a full prefix match is fine, but
    # a move NOT in any line at the first ply diverges everything.
    assert find_opening(["e2e4", "e7e5", "b1a3"]) is None


def test_find_opening_tie_break_italian_vs_ruy_lopez():
    # Italian and Ruy Lopez share e2e4 e7e5 g1f3 b8c6; both are 5 plies long,
    # so the length tie-break does not apply and order in OPENINGS decides.
    # Ruy Lopez precedes Italian in OPENINGS, so it wins the tie.
    result = find_opening(["e2e4", "e7e5", "g1f3", "b8c6"])
    assert result is not None
    assert result.name_id == "ruy_lopez"


def test_next_book_move_each_opening_each_step():
    for opening in OPENINGS:
        line = opening.moves_uci
        for i in range(len(line)):
            assert next_book_move(opening, line[:i]) == line[i]
        # Book exhausted -> None.
        assert next_book_move(opening, line) is None


def test_is_in_book_empty_and_diverged():
    assert is_in_book([]) is True
    kg = _opening("gambit_raja")
    assert is_in_book(["e2e4", "e7e5", "g1f3"], kg) is False
    assert is_in_book(["e2e4", "e7e5", "f2f4"], kg) is True


# ---------- worker ----------

def test_worker_book_path_skips_stockfish():
    # Book path must not consult Stockfish at all.
    worker = make_worker(opening="gambit_raja", mode="both")
    worker.engine = MagicMock(spec=Engine)
    worker.board.push_uci("e2e4")
    worker.board.push_uci("e7e5")
    worker._history = ["e2e4", "e7e5"]
    captured = _capture(worker)
    worker._analyse_current()
    worker.engine.analyse.assert_not_called()
    payload = captured[-1]
    assert payload["arrows"][0] == BUKU_ARROW
    assert payload["candidates"] == []
    assert payload["opening"] == {
        "name": "King's Gambit",
        "in_book": True,
        "next_move": "f2f4",
    }


@pytest.mark.skipif(not HAS_STOCKFISH, reason="bundled stockfish missing")
def test_worker_diverged_uses_engine_arrows():
    worker = make_worker(opening="gambit_raja", mode="both")
    worker.engine = Engine(ENGINE)
    try:
        worker.board.push_uci("e2e4")
        worker.board.push_uci("e7e5")
        worker.board.push_uci("g1f3")
        worker._history = ["e2e4", "e7e5", "g1f3"]
        captured = _capture(worker)
        worker._analyse_current()
        payload = captured[-1]
        assert payload["opening"]["in_book"] is False
        assert len(payload["arrows"]) >= 1
        assert all(a.get("tag") != "BUKU" and a.get("color") != "#fbbf24"
                   for a in payload["arrows"])
    finally:
        worker.engine.close()


@pytest.mark.skipif(not HAS_STOCKFISH, reason="bundled stockfish missing")
def test_worker_no_opening_engine_arrows():
    worker = make_worker(opening=None, mode="both")
    worker.engine = Engine(ENGINE)
    try:
        captured = _capture(worker)
        worker._analyse_current()
        payload = captured[-1]
        assert len(payload["arrows"]) >= 1
        assert payload["opening"] == {
            "name": None, "in_book": False, "next_move": None,
        }
    finally:
        worker.engine.close()


def test_update_settings_opening_none_clears_previous_opening():
    # BUG: update_settings filters out None, so "Engine only" (opening=None)
    # never clears a previously selected opening.
    worker = make_worker(opening="gambit_raja", mode="both")
    assert worker.settings["opening"] == "gambit_raja"
    worker.update_settings(opening=None)
    assert worker.settings["opening"] is None


def test_apply_detected_move_appends_history():
    worker = make_worker(mode="both")
    move = chess.Move.from_uci("e2e4")
    worker._apply_detected_move(move)
    assert worker._history == ["e2e4"]
    worker._apply_detected_move(chess.Move.from_uci("e7e5"))
    assert worker._history == ["e2e4", "e7e5"]


def test_reset_board_clears_history():
    worker = make_worker(mode="both")
    worker._apply_detected_move(chess.Move.from_uci("e2e4"))
    assert worker._history == ["e2e4"]
    worker.reset_board(chess.Board())
    assert worker._history == []
    assert worker.board.fen() == chess.Board().fen()


# ---------- panel ----------

@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    yield app


def test_settings_dropdown_has_engine_only_plus_ten_openings(app):
    panel = CoachPanel()
    assert panel.opening.count() == 11
    assert panel.opening.itemText(0) == "Engine only"
    for i, opening in enumerate(OPENINGS, start=1):
        assert panel.opening.itemText(i) == opening.name
    assert len(panel._opening_items) == 11
    assert panel._opening_items[0] == ("Engine only", None)
    for i, opening in enumerate(OPENINGS, start=1):
        assert panel._opening_items[i] == (opening.name, opening.name_id)


def test_selecting_opening_emits_name_id(app):
    panel = CoachPanel()
    emitted = []
    panel.settings_changed.connect(emitted.append)
    # Index 1 = Queen's Gambit -> gambit_ratu.
    panel.opening.setCurrentIndex(1)
    assert emitted[-1]["opening"] == "gambit_ratu"
    # Index 7 = Ruy Lopez -> ruy_lopez (0 is "Engine only").
    panel.opening.setCurrentIndex(7)
    assert emitted[-1]["opening"] == "ruy_lopez"


def test_engine_only_emits_opening_none(app):
    panel = CoachPanel()
    emitted = []
    panel.settings_changed.connect(emitted.append)
    # Combo opens on index 0 already; move away then back so the signal fires.
    panel.opening.setCurrentIndex(1)
    panel.opening.setCurrentIndex(0)
    assert emitted[-1]["opening"] is None
    assert "mode" in emitted[-1] and "arrows" in emitted[-1]


def test_set_analysis_updates_opening_status_label(app):
    panel = CoachPanel()
    panel.set_analysis({"opening": {"name": "King's Gambit",
                                    "in_book": True, "next_move": "f2f4"}})
    assert panel.opening_status.text() == "Opening: King's Gambit — in book"

    panel.set_analysis({"opening": {"name": "Sicilian",
                                    "in_book": False, "next_move": None}})
    assert panel.opening_status.text() == "Opening: Sicilian"

    panel.set_analysis({"opening": {"name": None,
                                    "in_book": False, "next_move": None}})
    assert panel.opening_status.text() == "Opening: Engine only"

    panel.set_analysis({})
    assert panel.opening_status.text() == "Opening: Engine only"


# ---------- integration: King's Gambit game ----------

@pytest.mark.skipif(not HAS_STOCKFISH, reason="bundled stockfish missing")
def test_kings_gambit_integration_then_exit_book():
    worker = make_worker(opening="gambit_raja", mode="both")
    worker.engine = Engine(ENGINE)
    try:
        captured = _capture(worker)

        # 1.e4 e5 -> still in book, BUKU arrow points to f2f4.
        worker._apply_detected_move(chess.Move.from_uci("e2e4"))
        worker._apply_detected_move(chess.Move.from_uci("e7e5"))
        worker._analyse_current()
        payload = captured[-1]
        assert payload["opening"]["in_book"] is True
        assert payload["opening"]["next_move"] == "f2f4"
        assert payload["arrows"][0] == BUKU_ARROW

        # 2.f4 -> book exhausted (King's Gambit line is 3 plies), falls back
        # to engine on the next analysis.
        worker._apply_detected_move(chess.Move.from_uci("f2f4"))
        worker._analyse_current()
        payload = captured[-1]
        assert payload["opening"]["in_book"] is False
        assert payload["opening"]["next_move"] is None
        assert len(payload["arrows"]) >= 1
        assert all(a.get("tag") != "BUKU" for a in payload["arrows"])

        # Opponent plays outside a fresh book line -> engine, in_book False.
        worker2 = make_worker(opening="gambit_raja", mode="both")
        worker2.engine = Engine(ENGINE)
        try:
            worker2.board.push_uci("e2e4")
            worker2.board.push_uci("e7e5")
            worker2._history = ["e2e4", "e7e5"]
            captured2 = _capture(worker2)
            worker2._analyse_current()
            assert captured2[-1]["opening"]["in_book"] is True

            worker2.board.push_uci("g1f3")   # not f2f4 -> exit book
            worker2._history = ["e2e4", "e7e5", "g1f3"]
            worker2._analyse_current()
            payload = captured2[-1]
            assert payload["opening"]["in_book"] is False
            assert all(a.get("tag") != "BUKU" for a in payload["arrows"])
        finally:
            worker2.engine.close()
    finally:
        worker.engine.close()
