"""Tests for Stockfish wrapper + move classification. Headless, uses bundled engine."""
import os
import sys

import chess
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chess_overlay.engine import (Candidate, Engine, classify_move, cp_text,
                                 score_to_cp)

ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "engine", "stockfish.exe")


def cand(uci, cp, san=None):
    move = chess.Move.from_uci(uci)
    return Candidate(move=move, san=san or uci, cp=cp)


def test_score_to_cp_mate_is_huge_and_monotonic():
    assert score_to_cp(chess.engine.PovScore(chess.engine.Mate(1), chess.WHITE)) >= 9990
    assert score_to_cp(chess.engine.PovScore(chess.engine.Mate(-1), chess.WHITE)) <= -9990
    m1 = score_to_cp(chess.engine.PovScore(chess.engine.Mate(1), chess.WHITE))
    m3 = score_to_cp(chess.engine.PovScore(chess.engine.Mate(3), chess.WHITE))
    assert m1 > m3
    assert cp_text(300) == "+3.00" and cp_text(-45) == "-0.45"


def test_classify_blunder_mistake_inaccuracy_thresholds():
    board = chess.Board()
    cands = [cand("e2e4", 50), cand("d2d4", 40), cand("g1f3", 30)]
    assert classify_move(board, chess.Move.from_uci("a2a3"), -300, cands)[0] == "Blunder"
    assert classify_move(board, chess.Move.from_uci("a2a3"), -60, cands)[0] == "Mistake"
    assert classify_move(board, chess.Move.from_uci("a2a3"), -5, cands)[0] == "Inaccuracy"
    assert classify_move(board, chess.Move.from_uci("a2a3"), 20, cands)[0] == "Good"


def test_classify_best_great_brilliant():
    board = chess.Board()
    # equal second choice -> plain Best
    flat = [cand("e2e4", 40), cand("d2d4", 35), cand("g1f3", 20)]
    assert classify_move(board, chess.Move.from_uci("e2e4"), 40, flat)[0] == "Best"
    # unique good move -> Great
    unique = [cand("e2e4", 40), cand("d2d4", -80), cand("g1f3", -120)]
    assert classify_move(board, chess.Move.from_uci("e2e4"), 40, unique)[0] == "Great"
    # already winning big -> no Brilliant label
    winning = [cand("e2e4", 800), cand("d2d4", 600)]
    assert classify_move(board, chess.Move.from_uci("e2e4"), 800, winning)[0] in ("Great", "Best")


def test_classify_brilliant_requires_sacrifice_when_gap_small():
    # Black queen on d5 can be taken by the white knight, but a "quiet" best is fine too.
    board = chess.Board("4k3/8/8/3q4/8/8/8/4K1N1 w - - 0 1")
    # 1...Qxd5 style: white knight g1 cannot reach; use a real sacrifice position instead.
    board = chess.Board("rnbqkbnr/ppp1pppp/8/3p4/8/5N2/PPPPPPPP/RNBQKB1R w KQkq - 0 2")
    move = chess.Move.from_uci("f3g5")  # not a sac, just a normal developing move
    cands = [cand("f3g5", 30), cand("d2d4", 10), cand("e2e3", 0)]
    label = classify_move(board, move, 30, cands)[0]
    assert label in ("Best", "Excellent", "Good", "Great")


@pytest.mark.skipif(not os.path.exists(ENGINE), reason="bundled stockfish missing")
def test_engine_refuses_illegal_position_and_survives():
    eng = Engine(ENGINE)
    try:
        # 24 kings/queens — syntactically a FEN, illegal chess. Stockfish exits
        # on this, so the wrapper must never send it.
        bad = chess.Board("krpbbk2/kkkb1n2/rkPppp2/rNK5/rnnrrk2/r2kk3/rKKNKNrr/KKKKKKkk w - - 0 1")
        assert not bad.is_valid()
        with pytest.raises(ValueError):
            eng.analyse(bad, time_limit=0.2)
        assert eng.engine is not None
        good = eng.analyse(chess.Board(), time_limit=0.2)
        assert good, "engine must still work after refusing an illegal board"
    finally:
        eng.close()


@pytest.mark.skipif(not os.path.exists(ENGINE), reason="bundled stockfish missing")
def test_engine_restarts_itself_after_the_process_dies():
    eng = Engine(ENGINE)
    try:
        eng.engine.quit()                      # simulate a crash
        cands = eng.analyse(chess.Board(), time_limit=0.2)
        assert len(cands) >= 1
    finally:
        eng.close()


@pytest.mark.skipif(not os.path.exists(ENGINE), reason="bundled stockfish missing")
def test_real_engine_multipv_is_sorted_and_legal():
    eng = Engine(ENGINE)
    try:
        board = chess.Board()
        cands = eng.analyse(board, multipv=4, time_limit=0.3)
        assert len(cands) == 4
        assert all(c.move in board.legal_moves for c in cands)
        assert [c.cp for c in cands] == sorted([c.cp for c in cands], reverse=True)
        labelled = eng.label_candidates(board, cands)
        assert labelled[0][1] in ("Best", "Great", "Brilliant")
    finally:
        eng.close()


@pytest.mark.skipif(not os.path.exists(ENGINE), reason="bundled stockfish missing")
def test_real_engine_flags_hanging_queen_blunder():
    eng = Engine(ENGINE)
    try:
        # After 1.f3 e5, White's 2.g4?? allows 2...Qh4# (fool's mate).
        before = chess.Board("rnbqkbnr/pppp1ppp/8/4p3/8/5P2/PPPPP1PP/RNBQKBNR w KQkq - 0 2")
        move = chess.Move.from_uci("g2g4")
        label, loss, why, cp = eng.evaluate_move(before, move, time_limit=0.3)
        assert label in ("Blunder", "Mistake")
        assert loss > 100
    finally:
        eng.close()


@pytest.mark.skipif(not os.path.exists(ENGINE), reason="bundled stockfish missing")
def test_real_engine_evaluate_best_move_is_best_label():
    eng = Engine(ENGINE)
    try:
        board = chess.Board()
        cands = eng.analyse(board, multipv=4, time_limit=0.3)
        label, loss, why, cp = eng.evaluate_move(board, cands[0].move, cands)
        assert label in ("Best", "Great", "Brilliant")
        assert loss == 0
    finally:
        eng.close()
