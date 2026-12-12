"""Background coach thread: receives board screenshots, tracks the game, runs Stockfish.

Capture itself happens on the GUI thread (see main.py) so the overlay can be
hidden in time on machines where Windows capture-exclusion is unavailable.
"""
from __future__ import annotations

import queue
import threading

import chess
import cv2
from PySide6.QtCore import QThread, Signal

from .engine import LABEL_STYLE, Engine, cp_text
from .recognizer import Recognizer
from .tracker import OBS_UNKNOWN, board_from_observed, infer, observed_from_board

STABLE_DIFF = 1.6   # mean grey difference between frames that counts as "at rest"


class CoachWorker(QThread):
    status = Signal(str, str)             # message, kind ("ok"/"warn"/"info"/"error")
    board_changed = Signal(str, bool)     # fen, is_my_turn
    analysis_ready = Signal(dict)
    verdict_ready = Signal(dict)
    orientation_changed = Signal(bool)    # board is now read with this flip
    calibration_changed = Signal()        # templates/orientation changed: save them
    error = Signal(str)

    def __init__(self, engine_path: str, recognizer: Recognizer, parent=None):
        super().__init__(parent)
        self.engine_path = engine_path
        self.recognizer = recognizer
        self.board = chess.Board()
        self.settings = {
            "mode": "auto",          # auto | white | black | both
            "arrows": "best",        # best | top3
            "think_time": 0.4,
            "tolerance": 1,
        }
        self.settings_lock = threading.Lock()

        self._running = False
        self._wake = threading.Event()
        self._frames = queue.Queue(maxsize=1)
        self._pending_analyse = False
        self._last_observed = None
        self._stable = 0
        self._prev_gray = None
        self._cache_fen = None
        self._cache_candidates = None
        self._misses = 0
        self.engine = None

    # ---- called from the GUI thread ------------------------------------
    def stop(self):
        self._running = False
        self._wake.set()
        self.wait(4000)

    def update_settings(self, **kwargs):
        with self.settings_lock:
            self.settings.update({k: v for k, v in kwargs.items() if v is not None})
        if "mode" in kwargs or "arrows" in kwargs:
            self.request_analysis()

    def reset_board(self, board: chess.Board):
        self.board = board.copy()
        self._cache_fen = None
        self._cache_candidates = None
        self._last_observed = observed_from_board(board)
        self._stable = 0
        self._misses = 0
        self._prev_gray = None

    def feed(self, image):
        try:
            while True:
                self._frames.get_nowait()
        except queue.Empty:
            pass
        try:
            self._frames.put_nowait(image)
        except queue.Full:
            pass
        self._wake.set()

    def request_analysis(self):
        self._pending_analyse = True
        self._wake.set()

    def my_color(self):
        with self.settings_lock:
            mode = self.settings["mode"]
        if mode == "white":
            return chess.WHITE
        if mode == "black":
            return chess.BLACK
        return chess.WHITE if not self.recognizer.flipped else chess.BLACK

    def _cfg(self, key):
        with self.settings_lock:
            return self.settings[key]

    # ---- worker loop ----------------------------------------------------
    def run(self):
        try:
            self.engine = Engine(self.engine_path)
        except Exception as exc:
            self.error.emit(f"Stockfish failed to start: {exc}")
            return
        self._running = True
        self.board_changed.emit(self.board.fen(), self.board.turn == self.my_color())
        try:
            self._analyse_current()
            while self._running:
                self._wake.wait(0.5)
                self._wake.clear()
                if not self._running:
                    break
                if self._pending_analyse:
                    self._pending_analyse = False
                    self._analyse_current()
                try:
                    image = self._frames.get_nowait()
                except queue.Empty:
                    continue
                self._handle_frame(image)
        finally:
            if self.engine:
                self.engine.close()
            self.engine = None

    def _handle_frame(self, image):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if self._prev_gray is not None and gray.shape == self._prev_gray.shape:
            diff = float(cv2.absdiff(gray, self._prev_gray).mean())
        else:
            diff = 999.0
        self._prev_gray = gray
        if diff > STABLE_DIFF:
            self._stable = 0
            return
        self._stable += 1
        if self._stable < 2:      # wait out piece-move animations
            return
        try:
            observed = self.recognizer.classify_image(image)
        except Exception as exc:
            self.error.emit(f"Recognition failed: {exc}")
            return
        if observed == self._last_observed:
            return
        result = infer(self.board, observed, max_diff=int(self._cfg("tolerance")),
                       max_plies=2)
        if not result:
            # The site flips the board when you switch sides. If the current
            # orientation explains nothing, try the opposite one.
            try:
                alt = self.recognizer.classify_image(
                    image, flipped=not self.recognizer.flipped)
            except Exception:
                alt = None
            if alt is not None and alt != observed:
                alt_result = infer(self.board, alt, max_diff=int(self._cfg("tolerance")),
                                   max_plies=2)
                # "unchanged" counts: the board flipped while the position stayed
                # the same, so the correct orientation simply matches our board.
                if alt_result or alt_result.reason == "unchanged":
                    self.recognizer.flipped = not self.recognizer.flipped
                    observed, result = alt, alt_result
                    side = "Black" if self.recognizer.flipped else "White"
                    self.orientation_changed.emit(self.recognizer.flipped)
                    self.calibration_changed.emit()
                    self.status.emit(f"Board flipped on screen — now reading with {side} at the bottom.",
                                     "info")
            if not result:
                self._misses += 1
                if self._misses in (3, 10):
                    self.status.emit(
                        "Board changed but no legal move explains it — press "
                        "“Sync from screen”, or recalibrate (try the other colour "
                        "at the bottom).", "warn")
            return
        self._last_observed = observed
        if not result:
            if result.reason.startswith(("ambiguous", "no legal")):
                self._misses += 1
                if self._misses in (3, 10):
                    self.status.emit(
                        "Board changed but no legal move explains it — recalibrate "
                        "or press “Sync from screen”.", "warn")
            return
        self._misses = 0
        for move in result.moves:
            self._apply_detected_move(move)
        self.board_changed.emit(self.board.fen(), self.board.turn == self.my_color())
        self._analyse_current()

    def _apply_detected_move(self, move: chess.Move):
        mover = self.board.turn
        before = self.board.copy()
        san = before.san(move)
        if self._cfg("mode") == "both" or mover == self.my_color():
            verdict = self._judge(before, move, san)
            if verdict:
                self.verdict_ready.emit(verdict)
        self.board.push(move)
        if self._cache_fen != before.fen():
            self._cache_fen = None
            self._cache_candidates = None
        self.status.emit(f"Move played: {san}", "info")

    def _judge(self, before: chess.Board, move: chess.Move, san: str):
        if not before.is_valid():
            self.status.emit("Skipping review of an illegal position.", "warn")
            return None
        try:
            cands = self._cache_candidates if self._cache_fen == before.fen() else None
            if cands is None:
                cands = self.engine.analyse(before, multipv=4,
                                            time_limit=float(self._cfg("think_time")))
            label, loss, why, cp = self.engine.evaluate_move(
                before, move, cands, time_limit=float(self._cfg("think_time")))
        except Exception as exc:
            self.error.emit(f"Move review failed: {exc}")
            return None
        tag, color = LABEL_STYLE[label]
        if cp <= -9000:
            detail = "mated"
        elif cp >= 9000:
            detail = "mate"
        elif loss:
            detail = f"-{loss / 100:.2f}"
        else:
            detail = "best"
        return {"san": san, "label": label, "tag": tag, "color": color,
                "loss": loss, "why": why, "detail": detail, "cp_text": cp_text(cp)}

    def _is_analysis_turn(self) -> bool:
        return self._cfg("mode") == "both" or self.board.turn == self.my_color()

    def _analyse_current(self):
        if self.engine is None:
            return
        if not self.board.is_valid():
            self.analysis_ready.emit({"arrows": [], "candidates": [], "fen": self.board.fen(),
                                      "my_turn": False, "turn": _turn_name(self.board),
                                      "note": "Position looks illegal — press “Sync from screen”."})
            self.status.emit("The tracked position is illegal. Recalibrate or Sync from screen.", "warn")
            return
        if not self._is_analysis_turn():
            self.analysis_ready.emit({"arrows": [], "candidates": [], "fen": self.board.fen(),
                                      "my_turn": False, "turn": _turn_name(self.board),
                                      "note": "Opponent to move — arrows return on your turn."})
            return
        if self._cache_fen == self.board.fen() and self._cache_candidates:
            cands = self._cache_candidates
        else:
            self.status.emit("Thinking…", "info")
            try:
                cands = self.engine.analyse(self.board, multipv=4,
                                            time_limit=float(self._cfg("think_time")))
            except Exception as exc:
                self.error.emit(f"Analysis failed: {exc}")
                return
            self._cache_fen = self.board.fen()
            self._cache_candidates = cands
        labelled = self.engine.label_candidates(self.board, cands)
        payload = self._payload(cands, labelled)
        self.analysis_ready.emit(payload)
        best = payload["candidates"][0] if payload["candidates"] else None
        if best:
            self.status.emit(
                f"Your move ({_turn_name(self.board)}) — best: {best['san']} "
                f"{best['white_cp_text']} · {best['label']}", "ok")
        else:
            self.status.emit("No legal moves.", "info")

    def _payload(self, cands: list, labelled: list) -> dict:
        mover = self.board.turn
        rows = []
        for cand, label, loss in labelled:
            tag, color = LABEL_STYLE[label]
            rows.append({
                "san": cand.san, "uci": cand.move.uci(), "cp": cand.cp,
                "cp_text": cp_text(cand.cp),
                "white_cp_text": cp_text(cand.cp if mover == chess.WHITE else -cand.cp),
                "label": label, "tag": tag, "color": color,
                "pv": self._pv_san(cand.pv),
            })
        count = 1 if self._cfg("arrows") == "best" else min(3, len(rows))
        arrows = [{
            "from_sq": chess.parse_square(r["uci"][:2]),
            "to_sq": chess.parse_square(r["uci"][2:4]),
            "color": r["color"], "tag": r["tag"],
            "weight": 1.0 if i == 0 else 0.6,
        } for i, r in enumerate(rows[:count])]
        return {"arrows": arrows, "candidates": rows, "fen": self.board.fen(),
                "my_turn": self.board.turn == self.my_color(),
                "turn": _turn_name(self.board), "note": ""}

    def _pv_san(self, pv: list, limit: int = 6) -> str:
        b = self.board.copy()
        parts = []
        for mv in pv[:limit]:
            if mv not in b.legal_moves:
                break
            parts.append(b.san(mv))
            b.push(mv)
        return " ".join(parts)


def _turn_name(board: chess.Board) -> str:
    return "White" if board.turn == chess.WHITE else "Black"


def snapshot_board(recognizer: Recognizer, turn: bool = chess.WHITE) -> chess.Board:
    """One-shot classify for “Sync from screen”."""
    observed = recognizer.classify()
    if any(v is OBS_UNKNOWN for v in observed.values()):
        raise ValueError("Some squares could not be read — improve lighting or board size.")
    board = board_from_observed(observed, turn)
    if not board.is_valid():
        raise ValueError("Recognised position is not a legal chess position.")
    if not any(board.piece_at(sq) and board.piece_at(sq).piece_type == chess.KING
               for sq in chess.SQUARES):
        raise ValueError("No king found — is the calibration box on the board?")
    return board
