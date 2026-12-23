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
from .openings import OPENINGS
from .reader import flip_is_better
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
    resync_needed = Signal()              # board can't be explained: re-read it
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
            "opening": None,         # None = engine only, otherwise an opening name_id
        }
        self.settings_lock = threading.Lock()

        self._running = False
        self._stop_requested = False
        self._wake = threading.Event()
        self._frames = queue.Queue(maxsize=1)
        self._pending_analyse = False
        self._last_observed = None
        self._stable = 0
        self._prev_gray = None
        self._cache_fen = None
        self._cache_candidates = None
        self._history: list = []     # UCI moves pushed to self.board since reset
        self._misses = 0
        self._miss_reading = None
        self.engine = None

    # ---- called from the GUI thread ------------------------------------
    def stop(self):
        # The worker may still be booting Stockfish; remember the request so
        # `run` cannot flip `_running` back on after we asked it to stop.
        self._stop_requested = True
        self._running = False
        self._wake.set()
        if self.isRunning():
            self.wait(5000)

    def update_settings(self, **kwargs):
        with self.settings_lock:
            self.settings.update({k: v for k, v in kwargs.items() if v is not None})
        if "mode" in kwargs or "arrows" in kwargs or "opening" in kwargs:
            self.request_analysis()

    def reset_board(self, board: chess.Board):
        self.board = board.copy()
        self._cache_fen = None
        self._cache_candidates = None
        self._history = []
        self._last_observed = observed_from_board(board)
        self._stable = 0
        self._misses = 0
        self._miss_reading = None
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
        if self._stop_requested:
            if self.engine:
                self.engine.close()
            self.engine = None
            return
        self._running = True
        self.board_changed.emit(self.board.fen(), self.board.turn == self.my_color())
        try:
            self._analyse_current()
            while self._running and not self._stop_requested:
                self._wake.wait(0.5)
                self._wake.clear()
                if not self._running or self._stop_requested:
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
            self._running = False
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
            cells = self.recognizer.classify_cells(image)
            observed = self.recognizer.observed_from_cells(
                cells, self.recognizer.flipped)
        except Exception as exc:
            self.error.emit(f"Recognition failed: {exc}")
            return
        if observed == self._last_observed:
            self._misses = 0
            self._miss_reading = None
            return
        result = infer(self.board, observed, max_diff=int(self._cfg("tolerance")),
                       max_plies=2)
        if result.reason == "unchanged":
            # Same position (possibly with one noisy square): not a move and
            # not a reason to re-sync or flip.
            self._last_observed = observed
            self._misses = 0
            self._miss_reading = None
            return
        adopted = False
        if not result:
            alt_result, alt_observed = self._retry_opposite(cells, observed)
            if alt_observed is not None:
                observed, result, adopted = alt_observed, alt_result, True
        if not result and not adopted:
            self._note_miss(observed)
            return
        self._last_observed = observed
        self._misses = 0
        self._miss_reading = None
        for move in (result.moves if result else []):
            self._apply_detected_move(move)
        self.board_changed.emit(self.board.fen(), self.board.turn == self.my_color())
        self._analyse_current()

    def _retry_opposite(self, cells, observed):
        """Explain the frame with the board read the other way round.

        Sites flip the board when you take Black. The opposite reading is only
        adopted when it is clearly the more plausible one (or an exact match
        after a flip while idle); a single noisy square must not swap the
        player's side in auto mode.
        """
        try:
            alt = self.recognizer.observed_from_cells(
                cells, not self.recognizer.flipped)
        except Exception:
            return None, None
        if alt == observed:
            return None, None
        alt_result = infer(self.board, alt, max_diff=int(self._cfg("tolerance")),
                           max_plies=2)
        if not alt_result and alt_result.reason != "unchanged":
            return None, None
        if (alt_result.reason != "unchanged"
                and not flip_is_better(observed, alt, self.board.turn,
                                       self.recognizer.flipped)):
            return None, None
        self.recognizer.flipped = not self.recognizer.flipped
        side = "Black" if self.recognizer.flipped else "White"
        self.orientation_changed.emit(self.recognizer.flipped)
        self.calibration_changed.emit()
        if alt_result.reason == "unchanged":
            self.status.emit(
                f"Board flipped on screen — now reading with {side} at the bottom.",
                "info")
        else:
            self.status.emit(
                f"Board orientation corrected — {side} at the bottom, so auto "
                "side follows it.", "info")
        return alt_result, alt

    def _note_miss(self, observed):
        """Unexplained change: ask the app to re-read the board from the screen."""
        if observed == self._miss_reading:
            self._misses += 1
        else:
            self._miss_reading = observed
            self._misses = 1
        if self._misses == 2:
            self.status.emit(
                "Board changed but no legal move explains it — re-reading the "
                "position automatically…", "info")
        if self._misses == 2 or (self._misses > 2 and (self._misses - 2) % 8 == 0):
            # Retry periodically if an automatic re-read could not settle the
            # position (e.g. the board was still animating or the turn was
            # ambiguous), until the budget or a manual Sync takes over.
            self.resync_needed.emit()
        elif self._misses == 12:
            self.status.emit(
                "Still can't follow the game — press “Sync from screen” or "
                "recalibrate (check which colour is at the bottom).", "warn")

    def _apply_detected_move(self, move: chess.Move):
        mover = self.board.turn
        before = self.board.copy()
        san = before.san(move)
        if self._cfg("mode") == "both" or mover == self.my_color():
            verdict = self._judge(before, move, san)
            if verdict:
                self.verdict_ready.emit(verdict)
        self.board.push(move)
        self._history.append(move.uci())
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

        # ---- opening book (resolved before Stockfish) ----
        opening_id = self._cfg("opening")
        history = list(self._history)
        selected = None
        if opening_id:
            selected = next((o for o in OPENINGS if o.name_id == opening_id), None)
        in_book = False
        next_uci = None
        if selected is not None:
            line = selected.moves_uci
            if (len(history) <= len(line)
                    and all(history[i] == line[i] for i in range(len(history)))):
                in_book = True
                if len(history) < len(line):
                    next_uci = line[len(history)]

        if next_uci is not None:
            # Book path: gold BUKU arrow replaces the engine arrow, never both.
            book_arrow = {
                "from_sq": chess.parse_square(next_uci[:2]),
                "to_sq": chess.parse_square(next_uci[2:4]),
                "color": "#fbbf24",   # gold, distinct from engine label colors
                "tag": "BUKU",
                "weight": 1.0,
            }
            payload = {"arrows": [book_arrow], "candidates": [], "fen": self.board.fen(),
                       "my_turn": self.board.turn == self.my_color(),
                       "turn": _turn_name(self.board), "note": "",
                       "opening": {"name": selected.name, "in_book": True,
                                   "next_move": next_uci}}
            self.analysis_ready.emit(payload)
            return

        # ---- engine path (existing logic, with opening info added) ----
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
        payload["opening"] = {"name": selected.name if selected else None,
                              "in_book": False, "next_move": None}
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
