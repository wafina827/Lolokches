"""Chess Screen Coach — real-time best-move arrows on top of any chess board.

Run:  python main.py            (GUI)
      python main.py --demo     (print Stockfish's top lines for the start position)
"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time

import chess
import numpy as np
from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from chess_overlay.capture import CaptureError, capture_settled, is_blank
from chess_overlay.engine import Engine, cp_text
from chess_overlay.overlay import CalibrationOverlay, OverlayWindow
from chess_overlay.panel import CoachPanel
from chess_overlay.reader import consensus, read_frame
from chess_overlay.recognizer import Geometry, Recognizer, grab_screen
from chess_overlay.tracker import square_diff
from chess_overlay.worker import CoachWorker

BASE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False)
                                           else __file__))
# PyInstaller onefile unpacks bundled data into _MEIPASS; the user-visible exe
# lives in BASE, so calibration is saved next to the exe.
RESOURCE_DIR = getattr(sys, "_MEIPASS", BASE)
BUNDLED_ENGINE = os.path.join(RESOURCE_DIR, "engine", "stockfish.exe")
EXTERNAL_ENGINE = os.path.join(BASE, "engine", "stockfish.exe")
DEFAULT_ENGINE = (EXTERNAL_ENGINE if os.path.exists(EXTERNAL_ENGINE)
                  else BUNDLED_ENGINE)
CALIB_PATH = os.path.join(BASE, "calibration", "board")
POLL_MS = 220


def _overlaps(x, y, w, h, bx, by, bw, bh) -> bool:
    return not (x + w <= bx or x >= bx + bw or y + h <= by or y >= by + bh)


def parking_position(board: QRect, panel_size, area: QRect, gap: int = 16):
    """Top-left for the panel that keeps it off the board, or None if impossible."""
    w, h = panel_size.width(), panel_size.height()
    bx, by, bw, bh = board.x(), board.y(), board.width(), board.height()

    def onscreen(x, y):
        return (area.left() <= x <= area.right() - w
                and area.top() <= y <= area.bottom() - h)

    candidates = [
        (bx + bw + gap, by),                       # right of the board
        (bx - w - gap, by),                        # left of the board
        (bx + bw + gap, by + bh - h),              # lower right
        (bx - w - gap, by + bh - h),               # lower left
        (area.right() - w - 12, area.top() + 12),  # screen corner fallback
        (area.left() + 12, area.top() + 12),
    ]
    for x, y in candidates:
        if onscreen(x, y) and not _overlaps(x, y, w, h, bx, by, bw, bh):
            return QPoint(x, y)
    return None


class CoachApp(QObject):
    def __init__(self, engine_path: str):
        super().__init__()
        self.engine_path = engine_path
        self.panel = CoachPanel()
        self.overlay = OverlayWindow()
        self.worker: CoachWorker | None = None
        self.recognizer: Recognizer | None = None
        self.cal_overlay: CalibrationOverlay | None = None
        self.needs_hide = False
        self.paused = False
        self.calibrating = False
        self._held_hotkeys: set = set()
        self._last_note = ""
        self._last_note_at = 0.0
        self._last_failure_at = 0.0
        self._pending_status: tuple | None = None

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.hotkey_timer = QTimer(self)
        self.hotkey_timer.timeout.connect(self._hotkeys)
        self.hotkey_timer.start(120)

        self.panel.calibrate_requested.connect(self.start_calibration)
        self.panel.sync_requested.connect(self.sync_from_screen)
        self.panel.analyze_requested.connect(self._analyse_now)
        self.panel.pause_toggled.connect(self._set_paused)
        self.panel.overlay_toggled.connect(self.overlay.show_overlay)
        self.panel.settings_changed.connect(self._on_settings)

        self.overlay.show()
        self.panel.show()
        QTimer.singleShot(250, self._startup)

    # ---- startup / calibration -----------------------------------------
    def _startup(self):
        if os.path.exists(CALIB_PATH + ".json") and os.path.exists(CALIB_PATH + ".npz"):
            try:
                rec = Recognizer.load(CALIB_PATH)
                self.panel.set_status("Loaded saved calibration — reading the board…", "info")
                self._activate(rec, None)
                return
            except Exception as exc:
                self.panel.set_status(f"Saved calibration unreadable ({exc}) — calibrate again.", "warn")
        self.start_calibration()

    def start_calibration(self):
        if self.calibrating:
            return
        self.calibrating = True
        self._stop_watching()
        self.overlay.set_arrows([])
        self.panel.set_status(
            "Calibration: drag a box tightly around the board while it shows the "
            "STARTING position, then choose which colour is at the bottom.", "info")
        self.cal_overlay = CalibrationOverlay()
        self.cal_overlay.rect_selected.connect(self._calibration_rect)
        self.cal_overlay.cancelled.connect(self._calibration_cancelled)
        self.cal_overlay.show()
        self.cal_overlay.raise_()
        self.cal_overlay.activateWindow()

    def _calibration_cancelled(self):
        self.calibrating = False
        self.cal_overlay = None
        if self.recognizer is None:
            self.panel.set_status("Calibration cancelled — no saved calibration yet.", "warn")
        else:
            self.panel.set_status("Calibration cancelled — keeping previous calibration.", "warn")
            self._resume_watching()

    def _calibration_rect(self, rect: QRect):
        bottom, ok = QInputDialog.getItem(
            self.panel, "Board orientation",
            "Which colour is at the bottom of the board?", ["White", "Black"], 0, False)
        if not ok:
            self._calibration_cancelled()
            return
        if self.cal_overlay:
            self.cal_overlay.close()
            self.cal_overlay = None
        self.overlay.setVisible(False)
        panel_was_visible = self.panel.isVisible()
        self.panel.setVisible(False)
        QApplication.processEvents()
        time.sleep(0.25)
        screen = QApplication.screenAt(rect.center()) or QApplication.primaryScreen()
        dpr = float(screen.devicePixelRatio()) if screen else 1.0
        phys = QRect(int(round(rect.x() * dpr)), int(round(rect.y() * dpr)),
                     int(round(rect.width() * dpr)), int(round(rect.height() * dpr)))
        try:
            # Use a settled frame: a cursor, hover highlight or the board's own
            # animation would otherwise be baked into the learned templates.
            frames = capture_settled(
                lambda: grab_screen(phys.x(), phys.y(), phys.width(), phys.height()),
                want=3, minimum=2, timeout=1.5)
            image = frames[-1]
        except Exception as exc:
            self.panel.set_status(f"Screen capture failed: {exc}", "error")
            self._calibration_cancelled()
            return
        finally:
            self.panel.setVisible(panel_was_visible)
            self.overlay.setVisible(self.panel.overlay_chk.isChecked())

        rec = Recognizer(Geometry(phys.x(), phys.y(), phys.width(), phys.height()),
                         flipped=(bottom == "Black"), dpr=dpr)
        rec.learn_from_start(image)
        mismatches = square_diff(chess.Board(), rec.classify_image(image))
        if mismatches:
            self.calibrating = False
            QMessageBox.warning(
                self.panel, "Start position not recognised",
                "The box was saved, but the board does not look like the starting "
                f"position ({mismatches} squares off).\n\n"
                "Reset the board to the initial position, keep the pieces fully "
                "inside the box, and calibrate again.")
            self.panel.set_status("Calibration failed — board must show the starting position.", "warn")
            return
        try:
            rec.save(CALIB_PATH)
        except Exception as exc:
            self.panel.set_status(f"Could not save calibration: {exc}", "warn")
        self.calibrating = False
        self.recognizer = rec
        self.panel.set_status("Calibration saved. Watching the board…", "ok")
        self._activate(rec, chess.Board())

    def _activate(self, rec: Recognizer, board):
        self.recognizer = rec
        self._refresh_scale(rec)
        self.overlay.set_board(rec.display_geometry(), rec.flipped)
        self._park_panel(rec.display_geometry())
        self._setup_capture_exclusion()
        if board is None:
            board = self._auto_board(rec)
        self.panel.set_board(board, rec.flipped)
        self._restart_worker(board)
        if self._pending_status is not None:
            message, kind = self._pending_status
            self._pending_status = None
            self.panel.set_status(message, kind)

    def _park_panel(self, board_geom):
        """Keep the control panel off the board: it would be captured with it."""
        screen = (QApplication.screenAt(QPoint(board_geom.x + board_geom.w // 2,
                                               board_geom.y + board_geom.h // 2))
                  or QApplication.primaryScreen())
        area = screen.availableGeometry()
        frame = self.panel.frameGeometry()
        target = parking_position(QRect(board_geom.x, board_geom.y,
                                        board_geom.w, board_geom.h),
                                  frame.size(), area)
        if target is not None:
            if target != frame.topLeft():
                self.panel.move(target)
            return
        if _overlaps(frame.x(), frame.y(), frame.width(), frame.height(),
                     board_geom.x, board_geom.y, board_geom.w, board_geom.h):
            self.panel.set_status(
                "The board fills the screen and the panel covers it — move the "
                "panel (drag its title bar) or hide it with Ctrl+Alt+B.", "warn")

    def _auto_board(self, rec: Recognizer):
        """Startup with saved calibration: figure out whether a game is underway."""
        self._pending_status = None
        start = chess.Board()
        error = None
        for turn in (chess.WHITE, chess.BLACK):
            try:
                board = self._snapshot(rec, turn)
            except Exception as exc:
                error = error or exc
                continue
            if board.fen() == start.fen():
                return board
            if turn == chess.BLACK:
                # Only "Black to move" produced a legal position, so the turn is
                # known — no need to ask.
                self._pending_status = ("Detected Black to move from the screen.", "ok")
                return board
            item, ok = QInputDialog.getItem(
                self.panel, "Game in progress",
                "A position was found on screen. Whose turn is it?",
                ["White", "Black"], 0, False)
            if not ok:
                return start
            if item == "White":
                return board
            try:
                return self._snapshot(rec, chess.BLACK, reference=board)
            except Exception as exc:
                self._pending_status = (
                    f"Turn set to Black, but the board could not be re-read ({exc}) "
                    "— press Sync from screen.", "warn")
                alt = board.copy(stack=False)
                alt.turn = chess.BLACK
                return alt
        self._pending_status = (f"Couldn't read the board on screen: {error}", "warn")
        return start

    def sync_from_screen(self):
        if self.calibrating:
            return
        if self.recognizer is None:
            self.panel.set_status(
                "Calibrate first — there is no board to sync from yet.", "warn")
            return
        tracked = self.worker.board.turn if self.worker is not None else chess.WHITE
        item, ok = QInputDialog.getItem(
            self.panel, "Sync from screen",
            "Whose turn is it right now?", ["White", "Black"],
            0 if tracked == chess.WHITE else 1, False)
        if not ok:
            return
        self.panel.set_status("Reading the board from the screen…", "info")
        QApplication.processEvents()
        # Stop polling so its own capture can't interleave with the settle loop.
        was_watching = self.timer.isActive()
        self.timer.stop()
        try:
            reference = self.worker.board.copy() if self.worker is not None else None
            board = self._snapshot(self.recognizer,
                                   chess.WHITE if item == "White" else chess.BLACK,
                                   reference=reference)
        except CaptureError as exc:
            self.panel.set_status(str(exc), "warn")
            return
        except Exception as exc:
            self.panel.set_status(f"Sync failed: {exc}", "warn")
            return
        finally:
            if was_watching:
                self.timer.start(POLL_MS)
        self._restart_worker(board)
        self.panel.set_board(board, self.recognizer.flipped)
        self.panel.set_status(f"Synced: {board.fen()}", "ok")

    def _snapshot(self, rec: Recognizer, turn: bool, reference=None):
        """Read a settled board from the screen (multi-frame, orientation-safe)."""
        reference = reference.copy() if reference is not None else None
        self._refresh_scale(rec)

        hide_overlay = self.needs_hide and self.overlay.isVisible()
        panel_was_visible = self.panel.isVisible()
        hide_panel = panel_was_visible and self._panel_covers_board(rec)
        if hide_overlay:
            self.overlay.setVisible(False)
        if hide_panel:
            self.panel.setVisible(False)
        if hide_overlay or hide_panel:
            QApplication.processEvents()
            time.sleep(0.05)                     # let the compositor update
        try:
            frames = capture_settled(rec.capture)
            readings = [read_frame(rec, frame, turn, reference) for frame in frames]
            best = consensus(readings, rec.flipped,
                             min_votes=max(2, (len(frames) + 1) // 2))
        finally:
            if hide_overlay:
                self.overlay.setVisible(self.panel.overlay_chk.isChecked())
            if hide_panel and panel_was_visible:
                self.panel.setVisible(True)

        if best.flipped != rec.flipped:
            rec.flipped = best.flipped
            self.overlay.set_board(rec.display_geometry(), rec.flipped)
            side = "Black" if rec.flipped else "White"
            self.panel.set_status(f"Board orientation: {side} at the bottom.", "info")
            try:
                rec.save(CALIB_PATH)
            except Exception:
                pass
        return best.board

    # ---- capture exclusion ---------------------------------------------
    def _setup_capture_exclusion(self):
        """Hide the overlay from screen capture so arrows never pollute recognition."""
        self.overlay.show()
        ok = self.overlay.apply_capture_exclusion()
        if ok and self.recognizer is not None:
            g = self.recognizer.display_geometry()          # logical (Qt)
            d = self.recognizer
            patch = QRect(g.x + max(2, g.w // 40), g.y + max(2, g.h // 40),
                          min(70, g.w // 4), min(70, g.h // 4))
            self.overlay.set_test_patch(patch)
            self.overlay.raise_()
            QApplication.processEvents()
            time.sleep(0.25)
            QApplication.processEvents()
            try:
                img = grab_screen(int(patch.x() * d.dpr), int(patch.y() * d.dpr),
                                  int(patch.width() * d.dpr), int(patch.height() * d.dpr))
                b, gch, r = img[:, :, 0].astype(int), img[:, :, 1].astype(int), img[:, :, 2].astype(int)
                visible = bool(np.any((r > 170) & (b > 170) & (gch < 110)))
                ok = not visible
            except Exception:
                ok = False
            finally:
                self.overlay.set_test_patch(None)
                QApplication.processEvents()
        self.needs_hide = not ok
        self.panel.set_capture_exclusion(ok)
        if not ok:
            self.panel.set_status(
                "This Windows build can't hide the overlay from capture — "
                "arrows will blink briefly while the screen is read.", "warn")

    # ---- worker lifecycle ----------------------------------------------
    def _restart_worker(self, board: chess.Board):
        self._stop_watching()
        if self.recognizer is None:
            return
        self.worker = CoachWorker(self.engine_path, self.recognizer, self)
        self.worker.reset_board(board)
        self.worker.update_settings(mode=self._mode(), arrows=self._arrows(),
                                    think_time=self.panel.think.value())
        self.worker.status.connect(self.panel.set_status)
        self.worker.board_changed.connect(self._on_board)
        self.worker.orientation_changed.connect(self._on_orientation)
        self.worker.calibration_changed.connect(self._save_calibration)
        self.worker.analysis_ready.connect(self._on_analysis)
        self.worker.verdict_ready.connect(self._on_verdict)
        self.worker.error.connect(lambda m: self.panel.set_status(m, "error"))
        self.worker.start()
        self._set_paused(False)
        self.timer.start(POLL_MS)

    def _stop_watching(self):
        self.timer.stop()
        if self.worker is not None:
            self.worker.stop()
            self.worker = None

    def _resume_watching(self):
        if self.worker is not None:
            self.timer.start(POLL_MS)

    def _set_paused(self, paused: bool):
        self.paused = paused
        self.panel.set_paused(paused)
        if paused:
            self.timer.stop()
            self.overlay.set_arrows([])
            self.panel.set_status("Paused — arrows hidden.", "info")
        elif self.worker is not None:
            self.timer.start(POLL_MS)
            self.panel.set_status("Watching the board…", "ok")

    def _analyse_now(self):
        if self.worker is not None:
            self.worker.request_analysis()

    # ---- polling --------------------------------------------------------
    def _poll(self):
        if self.paused or self.worker is None or self.recognizer is None:
            return
        if self._panel_covers_board(self.recognizer):
            self._note(
                "The panel covers the board — move it off the board (Ctrl+Alt+B "
                "hides it) so the position can be read.")
            return
        try:
            self._refresh_scale(self.recognizer)
            image = self._grab_board(self.recognizer)
            if is_blank(image):
                self._note(
                    "The captured screen is black — the board may be covered, or "
                    "the screen is locked or asleep.")
                return
        except CaptureError as exc:
            self._note(str(exc))
            return
        except Exception as exc:
            self._note(f"Capture failed: {exc}", "error")
            return
        self._recover()
        self.worker.feed(image)

    def _grab_board(self, rec: Recognizer):
        """Capture the board, hiding the overlay when Windows can't exclude it."""
        if self.needs_hide and self.overlay.isVisible():
            self.overlay.setVisible(False)
            QApplication.processEvents()
            time.sleep(0.035)
            try:
                return rec.capture()
            finally:
                self.overlay.setVisible(True)
        return rec.capture()

    def _panel_covers_board(self, rec: Recognizer) -> bool:
        g = rec.display_geometry()
        f = self.panel.geometry()          # client area: what actually paints
        return not (f.right() < g.x or f.left() > g.x + g.w - 1
                    or f.bottom() < g.y or f.top() > g.y + g.h - 1)

    def _refresh_scale(self, rec: Recognizer):
        """Keep the capture rectangle right if Windows display scaling changes."""
        g = rec.display_geometry()
        screen = QApplication.screenAt(QPoint(g.x + g.w // 2, g.y + g.h // 2))
        if screen is None:
            return
        dpr = float(screen.devicePixelRatio())
        if not dpr or abs(dpr - rec.dpr) < 0.01:
            return
        rec.geometry = rec.rescaled(dpr)
        rec.dpr = dpr
        self.overlay.set_board(rec.display_geometry(), rec.flipped)
        try:
            rec.save(CALIB_PATH)
        except Exception:
            pass
        self._note(
            f"Display scaling changed ({dpr:g}×) — the capture area was adjusted.",
            "info")

    def _note(self, message: str, kind: str = "warn"):
        """Show a problem once instead of re-printing it every poll."""
        now = time.time()
        if kind != "info":
            self._last_failure_at = now
        if message == self._last_note and now - self._last_note_at < 6.0:
            return
        self._last_note, self._last_note_at = message, now
        self.panel.set_status(message, kind)

    def _recover(self):
        """Clear a capture warning once reading works again."""
        if not self._last_note:
            return
        quiet = time.time() - self._last_failure_at
        self._last_note = ""
        if quiet >= 1.5:
            self.panel.set_status("Board readable again — watching…", "ok")

    # ---- worker signal handlers -----------------------------------------
    def _on_board(self, fen: str, is_my_turn: bool):
        flipped = self.recognizer.flipped if self.recognizer is not None else False
        self.panel.set_board(chess.Board(fen), flipped)

    def _on_orientation(self, flipped: bool):
        if self.recognizer is not None:
            self.overlay.set_board(self.recognizer.display_geometry(), flipped)

    def _save_calibration(self):
        if self.recognizer is None:
            return
        try:
            self.recognizer.save(CALIB_PATH)
        except Exception as exc:
            self.panel.set_status(f"Could not save the corrected calibration: {exc}", "warn")

    def _on_analysis(self, payload: dict):
        self.overlay.set_arrows(payload.get("arrows") or [])
        self.panel.set_analysis(payload)

    def _on_verdict(self, verdict: dict):
        self.overlay.set_verdict((verdict["label"], verdict["tag"],
                                  verdict["color"], verdict["detail"]))
        self.panel.set_verdict(verdict)

    def _on_settings(self, settings: dict):
        if self.worker is not None:
            self.worker.update_settings(**settings)

    def _mode(self):
        return ["auto", "white", "black", "both"][self.panel.mode.currentIndex()]

    def _arrows(self):
        return "best" if self.panel.arrows.currentIndex() == 0 else "top3"

    # ---- global hotkeys --------------------------------------------------
    def _hotkeys(self):
        if not hasattr(ctypes, "windll"):
            return
        user32 = ctypes.windll.user32
        def down(vk):
            return bool(user32.GetAsyncKeyState(vk) & 0x8000)
        if down(0x11) and down(0x12):          # Ctrl+Alt
            for vk, action in ((0x4F, "overlay"), (0x42, "panel"), (0x50, "pause")):
                if down(vk):
                    if action not in self._held_hotkeys:
                        self._held_hotkeys.add(action)
                        self._hotkey_action(action)
                    break
            return
        self._held_hotkeys.clear()

    def _hotkey_action(self, action: str):
        if action == "overlay":
            visible = not self.overlay.isVisible()
            self.overlay.setVisible(visible)
            self.panel.overlay_chk.blockSignals(True)
            self.panel.overlay_chk.setChecked(visible)
            self.panel.overlay_chk.blockSignals(False)
        elif action == "panel":
            self.panel.setVisible(not self.panel.isVisible())
        elif action == "pause":
            self.panel.pause_btn.setChecked(not self.panel.pause_btn.isChecked())


# --------------------------------------------------------------------------
def demo(engine_path: str) -> int:
    if not os.path.exists(engine_path):
        print(f"Stockfish not found at {engine_path}")
        return 1
    print("Stockfish:", engine_path)
    eng = Engine(engine_path)
    try:
        board = chess.Board()
        cands = eng.analyse(board, multipv=4, time_limit=1.0)
        print("\nStart position, top 4 lines (eval from White's view):")
        for cand, label, loss in eng.label_candidates(board, cands):
            print(f"  {cand.san:<8} {cp_text(cand.cp):>7}   {label}")
            if cand.pv:
                b = board.copy()
                pv = []
                for mv in cand.pv[:6]:
                    if mv not in b.legal_moves:
                        break
                    pv.append(b.san(mv))
                    b.push(mv)
                print(f"           {' '.join(pv)}")

        print("\nMove review example (1.f3 e5 2.g4?? allows a forced mate):")
        before = chess.Board("rnbqkbnr/pppp1ppp/8/4p3/8/5P2/PPPPP1PP/RNBQKBNR w KQkq - 0 2")
        label, loss, why, cp = eng.evaluate_move(before, chess.Move.from_uci("g2g4"))
        print(f"  g4 -> {label}  (loss {loss/100:.2f})  {why}")
    finally:
        eng.close()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Real-time chess coach overlay")
    parser.add_argument("--engine", default=DEFAULT_ENGINE, help="path to a UCI engine")
    parser.add_argument("--demo", action="store_true", help="print analysis, no GUI")
    args = parser.parse_args(argv)
    if args.demo:
        return demo(args.engine)
    if not os.path.exists(args.engine):
        print(f"Stockfish missing: {args.engine}\nRun download_engine.ps1 or point --engine at one.")
        return 1

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Chess Screen Coach")
    coach = CoachApp(args.engine)
    app.aboutToQuit.connect(lambda: coach._stop_watching())
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
