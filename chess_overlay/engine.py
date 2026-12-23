"""Stockfish wrapper + human-style move classification (Brilliant/Great/Best/.../Blunder).

Classification is a documented heuristic modelled on the labels players know
from online chess reviews. Thresholds live in classify_move() so they are easy
to tune and unit-test.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import chess
import chess.engine

PIECE_VALUES = {chess.PAWN: 100, chess.KNIGHT: 300, chess.BISHOP: 320,
                chess.ROOK: 500, chess.QUEEN: 900, chess.KING: 0}
MATE_CP = 10000

# label -> (short tag for arrows, QColor hex, human explanation)
LABEL_STYLE = {
    "Brilliant":  ("!!", "#00d7e6"),
    "Great":      ("!",  "#2f9bff"),
    "Best":       ("Best", "#51d66a"),
    "Excellent":  ("Excellent", "#9ede6d"),
    "Good":       ("Good", "#b7c94e"),
    "Inaccuracy": ("?", "#f2c94c"),
    "Mistake":    ("??", "#f2994a"),
    "Blunder":    ("??? Bad", "#eb5757"),
}


def verdict_title(label: str, tag: str | None) -> str:
    """Headline for a verdict/arrow label without saying the same word twice.

    Badge tags like "?!" or "!!" are shown before the word ("?! Inaccuracy"),
    but tags that already spell the label ("Best", "Excellent") are not repeated.
    """
    label = "" if label is None else str(label)
    tag = "" if tag is None else str(tag).strip()
    if not tag or tag.lower() == label.strip().lower():
        return label
    return f"{tag} {label}"


def score_to_cp(pov_score) -> int:
    """PovScore (or already-pov'd Score/Mate) -> bounded centipawns.

    Mate scores stay monotonic and huge so they sort above any material eval."""
    score = pov_score.relative if isinstance(pov_score, chess.engine.PovScore) else pov_score
    if score.is_mate():
        mate = score.mate()
        sign = 1 if mate > 0 else -1
        return sign * (MATE_CP - abs(mate) * 10)
    return int(score.score())


def loss_text(loss: int) -> str:
    """Human phrasing for centipawn loss (mate-sized values need words)."""
    if loss >= MATE_CP - 90:
        return "allows forced mate"
    if loss >= 100:
        return f"loses ~{loss / 100:.1f} pawns"
    return f"~{loss / 100:.1f} pawns worse"


def cp_text(cp: int) -> str:
    if abs(cp) >= MATE_CP - 90:
        mate_in = (MATE_CP - abs(cp)) // 10
        return f"M{'' if cp > 0 else '-'}{max(mate_in, 1)}"
    sign = "+" if cp >= 0 else "-"
    return f"{sign}{abs(cp) / 100:.2f}"


@dataclass
class Candidate:
    move: chess.Move
    san: str
    cp: int                       # from side-to-move's point of view
    pv: list = field(default_factory=list)

    @property
    def loss(self) -> int:        # filled relative to best by caller
        return getattr(self, "_loss", 0)


def material(board: chess.Board, color: bool) -> int:
    total = 0
    for sq, piece in board.piece_map().items():
        if piece.color == color:
            total += PIECE_VALUES[piece.piece_type]
    return total


def is_sacrifice(board: chess.Board, move: chess.Move) -> bool:
    """Static sacrifice test: give up a piece worth >=200cp more than captured,
    and the moved piece can be taken on its new square."""
    if move.promotion:
        return False
    moving = board.piece_at(move.from_square)
    if moving is None or moving.piece_type == chess.PAWN:
        return False
    captured = board.piece_at(move.to_square)
    captured_val = PIECE_VALUES[captured.piece_type] if captured else 0
    if board.is_en_passant(move):
        captured_val = PIECE_VALUES[chess.PAWN]
    if PIECE_VALUES[moving.piece_type] - captured_val < 200:
        return False
    after = board.copy()
    after.push(move)
    return after.is_attacked_by(not board.turn, move.to_square)


def classify_move(board_before: chess.Board, move: chess.Move, move_cp: int,
                  candidates: list) -> tuple:
    """Return (label, loss_cp, explanation).

    `candidates` are the analysed top moves of `board_before` (side-to-move POV),
    candidates[0] is the engine's best move.
    """
    best_cp = candidates[0].cp if candidates else move_cp
    loss = max(0, best_cp - move_cp)
    is_best = bool(candidates) and move == candidates[0].move
    gap = (candidates[0].cp - candidates[1].cp) if len(candidates) > 1 else 9999
    best_is_winning_big = best_cp >= 300

    if loss > 300:
        return "Blunder", loss, f"{loss_text(loss).capitalize()} vs best play."
    if loss > 100:
        return "Mistake", loss, f"{loss_text(loss).capitalize()} vs best play."
    if loss > 50:
        return "Inaccuracy", loss, f"{loss_text(loss).capitalize()} than best."
    if is_best:
        sac = is_sacrifice(board_before, move)
        if sac and not best_is_winning_big and best_cp >= -50:
            return "Brilliant", loss, "!! Best move — a material sacrifice that holds the evaluation."
        if gap >= 50 or gap >= 9999:
            return "Great", loss, "! The only move that doesn't drop the evaluation."
        return "Best", loss, "Engine's top choice."
    if loss <= 10:
        return "Excellent", loss, "Essentially as good as the best move."
    return "Good", loss, "Keeps the position fine."


class Engine:
    def __init__(self, path: str):
        self.path = path
        self.engine = None
        self._start()

    def _start(self):
        self.engine = chess.engine.SimpleEngine.popen_uci(self.path)
        try:
            self.engine.configure({"Threads": 4, "Hash": 128})
        except Exception:
            pass

    def _restart(self):
        try:
            self.engine.quit()
        except Exception:
            pass
        self.engine = None
        self._start()

    def close(self):
        try:
            if self.engine is not None:
                self.engine.quit()
        except Exception:
            pass

    def _raw_analyse(self, board: chess.Board, limit, multipv: int = None):
        """analyse() with one automatic restart if Stockfish died."""
        if not board.is_valid():
            raise ValueError("refusing to analyse an illegal position")
        kwargs = {"multipv": multipv} if multipv else {}
        for attempt in (0, 1):
            try:
                return self.engine.analyse(board, limit, **kwargs)
            except chess.engine.EngineTerminatedError:
                if attempt == 0:
                    self._restart()
                else:
                    raise
            except chess.engine.EngineError:
                if attempt == 0:
                    self._restart()
                else:
                    raise

    def analyse(self, board: chess.Board, multipv: int = 4,
                time_limit: float = 0.4, depth: int = None) -> list:
        """Top-`multipv` candidates for the side to move. `depth` overrides time."""
        limit = (chess.engine.Limit(depth=depth) if depth
                 else chess.engine.Limit(time=time_limit))
        infos = self._raw_analyse(board, limit, multipv=multipv)
        if isinstance(infos, dict):
            infos = [infos]
        out = []
        for info in infos:
            pv = info.get("pv") or []
            if not pv:
                continue
            cp = score_to_cp(info["score"].pov(board.turn))
            san_board = board.copy()
            out.append(Candidate(move=pv[0], san=san_board.san(pv[0]), cp=cp,
                                 pv=list(pv)))
        # MultiPV at very low depths can arrive slightly out of order; the rest
        # of the app relies on out[0] being the best move.
        out.sort(key=lambda c: c.cp, reverse=True)
        return out

    def evaluate_move(self, board_before: chess.Board, move: chess.Move,
                      candidates: list = None, time_limit: float = 0.4) -> tuple:
        """(label, loss, explanation, move_cp). Reuses candidates when possible,
        otherwise analyses the position after the move."""
        if candidates is None:
            candidates = self.analyse(board_before, multipv=4, time_limit=time_limit)
        for cand in candidates:
            if cand.move == move:
                label, loss, why = classify_move(board_before, move, cand.cp, candidates)
                return label, loss, why, cand.cp
        after = board_before.copy()
        after.push(move)
        if after.is_game_over():
            cp = -MATE_CP if after.is_checkmate() else 0
        else:
            infos = self._raw_analyse(after, chess.engine.Limit(time=time_limit))
            cp = -score_to_cp(infos["score"].pov(after.turn))  # back to mover POV
        label, loss, why = classify_move(board_before, move, cp, candidates)
        return label, loss, why, cp

    def label_candidates(self, board: chess.Board, candidates: list) -> list:
        """Attach a display label to each candidate (for the panel P1..P4 list)."""
        labelled = []
        for cand in candidates:
            label, loss, _ = classify_move(board, cand.move, cand.cp, candidates)
            cand._loss = loss
            labelled.append((cand, label, loss))
        return labelled
