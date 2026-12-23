"""Tes fitur pembukaan catur / opening book (AC 1-4, 8-9, 5-6, 10).

Jalur worker menggunakan Stockfish bundled di engine/stockfish.exe.
"""
from __future__ import annotations

import os
import sys

import chess
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from chess_overlay.engine import Engine
from chess_overlay.openings import (OPENINGS, find_opening, is_in_book,
                                    next_book_move)
from chess_overlay.worker import CoachWorker
from synth import make_recognizer

ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "engine", "stockfish.exe")

BUKU_ARROW = {
    "from_sq": chess.parse_square("f2"),
    "to_sq": chess.parse_square("f4"),
    "color": "#fbbf24",
    "tag": "BUKU",
    "weight": 1.0,
}


def kings_gambit():
    return next(o for o in OPENINGS if o.name_id == "gambit_raja")


def make_worker(opening=None, mode="both"):
    worker = CoachWorker(ENGINE, make_recognizer())
    worker.reset_board(chess.Board())
    if opening is not None:
        worker.update_settings(mode=mode, opening=opening)
    else:
        worker.update_settings(mode=mode)
    return worker


def make_worker_with_engine(opening=None, mode="both"):
    worker = make_worker(opening=opening, mode=mode)
    worker.engine = Engine(ENGINE)
    return worker


def _capture(worker):
    captured = []
    worker.analysis_ready.connect(captured.append)
    return captured


# ---------- openings.py (AC 1-4) ----------

def test_find_opening_returns_kings_gambit():
    result = find_opening(["e2e4", "e7e5", "f2f4"])
    assert result is not None
    assert result.name == "King's Gambit"
    assert result.name_id == "gambit_raja"


def test_find_opening_diverged_third_move_not_kings_gambit():
    result = find_opening(["e2e4", "e7e5", "g1f3"])
    assert result is None or result.name_id != "gambit_raja"


def test_next_book_move():
    kg = kings_gambit()
    assert next_book_move(kg, ["e2e4", "e7e5"]) == "f2f4"
    assert next_book_move(kg, ["e2e4", "e7e5", "f2f4"]) is None


def test_is_in_book():
    assert is_in_book([]) is True
    assert is_in_book(["e2e4", "e7e5", "g1f3"], kings_gambit()) is False


# ---------- worker settings (AC 8, 9) ----------

def test_update_settings_opening_triggers_reanalysis():
    worker = make_worker()
    worker.update_settings(opening="gambit_raja")
    assert worker.settings["opening"] == "gambit_raja"
    assert worker._pending_analyse is True


def test_default_opening_is_none():
    worker = make_worker()
    assert worker.settings["opening"] is None


# ---------- worker book path dengan Stockfish (AC 5, 6, 10) ----------

@pytest.mark.skipif(not os.path.exists(ENGINE), reason="bundled stockfish missing")
class TestWorkerBookPath:
    def test_worker_book_path_buku_arrow(self):
        # AC 5: dalam buku → panah BUKU mengganti mesin, kandidat kosong.
        worker = make_worker_with_engine(opening="gambit_raja", mode="both")
        try:
            worker.board.push_uci("e2e4")
            worker.board.push_uci("e7e5")
            worker._history = ["e2e4", "e7e5"]
            captured = _capture(worker)
            worker._analyse_current()
            payload = captured[-1]
            assert payload["arrows"][0] == BUKU_ARROW
            assert payload["candidates"] == []
            assert payload["opening"] == {
                "name": "King's Gambit",
                "in_book": True,
                "next_move": "f2f4",
            }
        finally:
            worker.engine.close()

    def test_worker_diverged_uses_engine_arrows(self):
        # AC 6: keluar dari buku (g1f3 bukan f2f4) → panah mesin, bukan BUKU.
        worker = make_worker_with_engine(opening="gambit_raja", mode="both")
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

    def test_worker_exit_book_then_engine_stays(self):
        # AC 10: mulai dalam buku, kemudian keluar → analisis berikutnya pakai
        # mesin dan in_book False.
        worker = make_worker_with_engine(opening="gambit_raja", mode="both")
        try:
            worker.board.push_uci("e2e4")
            worker.board.push_uci("e7e5")
            worker._history = ["e2e4", "e7e5"]
            captured = _capture(worker)
            worker._analyse_current()
            assert captured[-1]["opening"]["in_book"] is True
            assert captured[-1]["arrows"][0]["tag"] == "BUKU"

            worker.board.push_uci("g1f3")
            worker._history = ["e2e4", "e7e5", "g1f3"]
            captured2 = _capture(worker)
            worker._analyse_current()
            payload = captured2[-1]
            assert payload["opening"]["in_book"] is False
            assert len(payload["arrows"]) >= 1
            assert all(a.get("tag") != "BUKU" and a.get("color") != "#fbbf24"
                       for a in payload["arrows"])
        finally:
            worker.engine.close()

    def test_worker_no_opening_uses_engine(self):
        # AC 9: opening None → mesin selalu, info opening kosong.
        worker = make_worker_with_engine(opening=None, mode="both")
        try:
            captured = _capture(worker)
            worker._analyse_current()
            payload = captured[-1]
            assert len(payload["arrows"]) >= 1
            assert payload["opening"] == {"name": None,
                                          "in_book": False,
                                          "next_move": None}
        finally:
            worker.engine.close()
