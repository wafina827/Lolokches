"""Tests for reconstructing moves from recognised squares (no GUI needed)."""
import os
import sys

import chess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chess_overlay.tracker import (OBS_UNKNOWN, board_from_observed, fen_from_placement,
                                   infer, observed_from_board, orientation_score,
                                   square_diff)


def test_orientation_score_prefers_the_real_orientation():
    board = chess.Board()
    board.push_san("e4")
    board.push_san("e5")
    board.push_san("Nf3")
    upright = observed_from_board(board)
    # Reading the same pixels upside down is what a stale flip produces.
    rotated = {sq: upright[chess.square(7 - chess.square_file(sq),
                                        7 - chess.square_rank(sq))]
               for sq in chess.SQUARES}
    good = orientation_score(board_from_observed(upright, chess.WHITE), upright, False)
    bad = orientation_score(board_from_observed(rotated, chess.WHITE), rotated, False)
    assert good > bad
    # With the board flipped on screen the true read is still the plausible one.
    good_flipped = orientation_score(board_from_observed(upright, chess.WHITE),
                                     upright, True)
    bad_flipped = orientation_score(board_from_observed(rotated, chess.WHITE),
                                    rotated, True)
    assert good_flipped > bad_flipped


def observe_after(board, *moves):
    b = board.copy()
    for mv in moves:
        b.push(mv)
    return observed_from_board(b)


def test_start_position_unchanged_is_no_move():
    board = chess.Board()
    result = infer(board, observed_from_board(board))
    assert not result and result.reason == "unchanged"


def test_simple_pawn_move_is_inferred():
    board = chess.Board()
    result = infer(board, observe_after(board, chess.Move.from_uci("e2e4")))
    assert result.move == chess.Move.from_uci("e2e4")


def test_knight_and_opponent_reply_two_plies():
    board = chess.Board()
    observed = observe_after(board, chess.Move.from_uci("g1f3"), chess.Move.from_uci("d7d5"))
    result = infer(board, observed)
    assert [m.uci() for m in result.moves] == ["g1f3", "d7d5"]


def test_castling_is_inferred():
    board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    result = infer(board, observe_after(board, chess.Move.from_uci("e1g1")))
    assert result.move == chess.Move.from_uci("e1g1")


def test_en_passant_is_inferred():
    board = chess.Board()
    for mv in ("e2e4", "a7a6", "e4e5", "d7d5"):
        board.push_uci(mv)
    result = infer(board, observe_after(board, chess.Move.from_uci("e5d6")))
    assert result.move == chess.Move.from_uci("e5d6")


def test_promotion_piece_is_recovered():
    board = chess.Board("8/4P3/8/8/8/8/8/K6k w - - 0 1")
    result = infer(board, observe_after(board, chess.Move.from_uci("e7e8q")))
    assert result.move == chess.Move.from_uci("e7e8q")
    assert result.move.promotion == chess.QUEEN


def test_unknown_squares_are_ignored():
    board = chess.Board()
    observed = observe_after(board, chess.Move.from_uci("e2e4"))
    observed[chess.A8] = OBS_UNKNOWN
    observed[chess.H1] = OBS_UNKNOWN
    result = infer(board, observed)
    assert result.move == chess.Move.from_uci("e2e4")


def test_single_square_noise_is_tolerated_but_large_noise_is_not():
    board = chess.Board()
    observed = observe_after(board, chess.Move.from_uci("e2e4"))
    observed[chess.D5] = chess.Piece(chess.KNIGHT, chess.BLACK)  # 1 bogus square
    assert infer(board, observed, max_diff=1).move == chess.Move.from_uci("e2e4")

    noisy = observed_from_board(board)
    for sq in (chess.D5, chess.E5, chess.F5):
        noisy[sq] = chess.Piece(chess.QUEEN, chess.BLACK)
    assert not infer(board, noisy, max_diff=1)


def test_illegal_impossible_position_is_rejected():
    board = chess.Board()
    observed = observed_from_board(board)
    observed[chess.E2] = None
    observed[chess.E4] = chess.Piece(chess.PAWN, chess.WHITE)
    observed[chess.D1] = None  # queen vanished for no reason
    assert not infer(board, observed)


def test_fen_from_placement_roundtrips_start_position():
    board = chess.Board()
    observed = observed_from_board(board)
    assert fen_from_placement(observed, chess.WHITE) == board.fen()
    assert board_from_observed(observed, chess.BLACK).board_fen() == board.board_fen()
    assert board_from_observed(observed, chess.BLACK).turn == chess.BLACK


def test_fen_infers_castling_rights_after_rook_moves():
    board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    board.push_uci("a1a2")
    board.push_uci("a8a7")
    fen = fen_from_placement(observed_from_board(board), chess.WHITE)
    assert "K" in fen.split()[2] and "k" in fen.split()[2]
    assert "Q" not in fen.split()[2] and "q" not in fen.split()[2]


def test_a_single_noisy_square_on_the_current_position_counts_as_unchanged():
    board = chess.Board()
    observed = observed_from_board(board)
    observed[chess.D5] = chess.Piece(chess.KNIGHT, chess.BLACK)
    result = infer(board, observed, max_diff=1)
    assert not result and result.reason == "unchanged"
    assert not infer(board, observed, max_diff=0)
