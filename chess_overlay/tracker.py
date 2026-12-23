"""Reconstruct the game from recognised squares.

The recogniser only reports "what piece is on each square". The tracker finds
which legal move (or sequence of moves) turns the internal board into exactly
that arrangement. This is what makes the tool work on any site: no move feed,
no DOM, just the visible position.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import chess

# Observed square values: chess.Piece = piece, None = empty, OBS_UNKNOWN = not read
OBS_UNKNOWN = "?"


@dataclass
class Inference:
    moves: list = field(default_factory=list)
    diff: int = 0
    reason: str = ""

    @property
    def move(self):
        return self.moves[0] if self.moves else None

    def __bool__(self):
        return bool(self.moves)


def observed_from_board(board: chess.Board) -> dict:
    return {sq: board.piece_at(sq) for sq in chess.SQUARES}


def square_diff(board: chess.Board, observed: dict) -> int:
    """Number of squares where `board` disagrees with the observation."""
    return len(differing_squares(board, observed))


def differing_squares(board: chess.Board, observed: dict) -> set:
    out = set()
    for sq in chess.SQUARES:
        seen = observed.get(sq, OBS_UNKNOWN)
        if seen == OBS_UNKNOWN:
            continue
        actual = board.piece_at(sq)
        if seen is None and actual is None:
            continue
        if (seen is not None and actual is not None
                and seen.piece_type == actual.piece_type and seen.color == actual.color):
            continue
        out.add(sq)
    return out


def _maybe_moves(board: chess.Board, touched: set, first: bool) -> list:
    """Legal moves plausibly responsible for a change on a `touched` square.

    First ply: the piece left, entered, or captured on a touched square.
    Later plies: only the origin square is known to differ, so accept moves
    whose destination is now vacated (captures/re-captures) plus touched origins.
    """
    moves = []
    for mv in board.legal_moves:
        if first:
            if mv.from_square in touched or mv.to_square in touched:
                moves.append(mv)
        else:
            if mv.from_square in touched or mv.to_square in touched:
                moves.append(mv)
    return moves or list(board.legal_moves)


def infer(board: chess.Board, observed: dict, max_diff: int = 0,
          max_plies: int = 2, node_cap: int = 4000) -> Inference:
    """Find the move(s) that explain `observed`.

    max_diff tolerates mild recognition noise (default: exact match).
    max_plies=2 covers polls where the opponent's reply happened between frames.
    """
    start_diff = square_diff(board, observed)
    if start_diff <= max_diff:
        # A legal move always changes at least two squares (origin and
        # destination), so a one-square disagreement within tolerance is a
        # misread or mid-animation frame, not a new position.
        return Inference([], start_diff, "unchanged")

    for plies in range(1, max_plies + 1):
        found = []
        nodes = 0
        touched = differing_squares(board, observed)

        def walk(b: chess.Board, path: list, touched_now: set):
            nonlocal nodes
            if nodes > node_cap or (found and len(found) > 8):
                return
            nodes += 1
            if len(path) == plies:
                if square_diff(b, observed) <= max_diff:
                    found.append(list(path))
                return
            for mv in _maybe_moves(b, touched_now, first=not path):
                nb = b.copy(stack=False)
                nb.push(mv)
                walk(nb, path + [mv], differing_squares(nb, observed))

        walk(board, [], touched)
        if found:
            uniq = {tuple(m.uci() for m in p): p for p in found}
            if len(uniq) == 1:
                moves = next(iter(uniq.values()))
                return Inference(moves, square_diff_from_moves(board, moves, observed),
                                 f"{len(moves)} ply")
            return Inference([], 0, f"ambiguous ({len(uniq)} candidates)")
    return Inference([], square_diff(board, observed), "no legal explanation")


def square_diff_from_moves(board: chess.Board, moves: list, observed: dict) -> int:
    b = board.copy()
    for mv in moves:
        b.push(mv)
    return square_diff(b, observed)


def orientation_score(board: chess.Board, observed: dict, flipped: bool) -> int:
    """Plausibility of reading a board with a given orientation. Higher is better.

    Used when the same pixels could be read upright or upside down: the wrong
    reading is usually invalid, has pawns on the back ranks, or puts the
    opponent's pieces on the bottom two ranks where the player sits.
    """
    score = 0
    score += 100 if board.is_valid() else 0
    kings = sum(1 for c in (chess.WHITE, chess.BLACK)
                if len(board.pieces(chess.KING, c)) == 1)
    score += 30 * kings
    back_pawns = sum(1 for sq in chess.SQUARES
                     if (p := board.piece_at(sq)) and p.piece_type == chess.PAWN
                     and chess.square_rank(sq) in (0, 7))
    score -= 60 * back_pawns
    bottom = chess.BLACK if flipped else chess.WHITE
    rows = (6, 7) if flipped else (0, 1)      # screen-bottom ranks
    for sq in chess.SQUARES:
        if chess.square_rank(sq) not in rows:
            continue
        p = board.piece_at(sq)
        if p is not None:
            score += 12 if p.color == bottom else -12
    score -= sum(1 for v in observed.values() if v == OBS_UNKNOWN)
    return score


def _piece_char(piece) -> str:
    return piece.symbol() if piece else None


def fen_from_placement(observed: dict, turn: bool = chess.WHITE,
                       fullmove: int = 1) -> str:
    """Build a FEN from recognised squares (unknowns treated as empty).

    Castling rights are inferred from king/rook home squares; halfmove clock
    and en-passant are unknowable from a static image, so they reset to 0/-.
    """
    rows = []
    for rank in range(7, -1, -1):
        row, empties = "", 0
        for file in range(8):
            piece = observed.get(chess.square(file, rank))
            if piece is None or piece == OBS_UNKNOWN:
                empties += 1
                continue
            if empties:
                row += str(empties)
                empties = 0
            row += _piece_char(piece)
        if empties:
            row += str(empties)
        rows.append(row)

    castling = ""
    def piece_at(sq):
        p = observed.get(sq)
        return p if p not in (None, OBS_UNKNOWN) else None
    k = piece_at(chess.E1)
    if k and k.piece_type == chess.KING and k.color == chess.WHITE:
        if piece_at(chess.H1) == chess.Piece(chess.ROOK, chess.WHITE):
            castling += "K"
        if piece_at(chess.A1) == chess.Piece(chess.ROOK, chess.WHITE):
            castling += "Q"
    k = piece_at(chess.E8)
    if k and k.piece_type == chess.KING and k.color == chess.BLACK:
        if piece_at(chess.H8) == chess.Piece(chess.ROOK, chess.BLACK):
            castling += "k"
        if piece_at(chess.A8) == chess.Piece(chess.ROOK, chess.BLACK):
            castling += "q"
    return (f"{'/'.join(rows)} {'w' if turn else 'b'} {castling or '-'} - 0 {fullmove}")


def board_from_observed(observed: dict, turn: bool = chess.WHITE) -> chess.Board:
    return chess.Board(fen_from_placement(observed, turn))
