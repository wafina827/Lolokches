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

CURRENT_VERSION = "1.0.1"

import chess
import numpy as np
from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from chess_overlay.capture import CaptureError, capture_settled, is_blank
from chess_overlay.engine import Engine, cp_text
from chess_overlay.overlay import CalibrationOverlay, OverlayWindow
from chess_overlay.panel import CoachPanel
from chess_overlay.reader import resolve_board
from chess_overlay.recognizer import (Geometry, Recognizer, detect_bottom_color,
                                      fit_board_rect, grab_screen)
from chess_overlay.presets import PresetManager, apply_preset_to_recognizer
from chess_overlay.screens import (logical_rect_to_physical,
                                   physical_rect_to_logical)
from chess_overlay.tracker import (OBS_UNKNOWN, board_from_observed,
                                   square_diff)
from chess_overlay.updater import UpdateChecker, UpdateDialog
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
# JSON manifest for the in-app update prompt (see chess_overlay/updater.py).
# Published on the main branch; CSC_UPDATE_URL overrides it (e.g. a test server).
DEFAULT_UPDATE_URL = ("https://raw.githubusercontent.com/wafina827/Lolokches/"
                      "main/manifest.json")
UPDATE_URL = os.environ.get("CSC_UPDATE_URL", "").strip() or DEFAULT_UPDATE_URL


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
        self._syncing = False
        self._held_hotkeys: set = set()
        self._last_note = ""
        self._last_note_at = 0.0
        self._last_failure_at = 0.0
        self._pending_status: tuple | None = None
        self._last_fen = chess.Board().fen()
        self._auto_sync_at = 0.0
        self._resync_times: list = []
        self._update_checker = None
        self._update_dialog = None

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.hotkey_timer = QTimer(self)
        self.hotkey_timer.timeout.connect(self._hotkeys)
        self.hotkey_timer.start(120)

        self.panel.calibrate_requested.connect(self.start_calibration)
        self.panel.sync_requested.connect(self.sync_from_screen)
        self.panel.analyze_requested.connect(self._analyse_now)
        self.panel.reset_requested.connect(self.reset_and_auto_sync)
        self.panel.pause_toggled.connect(self._set_paused)
        self.panel.overlay_toggled.connect(self.overlay.show_overlay)
        self.panel.settings_changed.connect(self._on_settings)

        # Preset manager for built-in and user calibrations
        self.preset_mgr = PresetManager()
        self._calib_use_preset: tuple | None = None  # (templates, meta) when using a preset

        self.overlay.show()
        self.panel.show()
        QTimer.singleShot(250, self._startup)
        # Check for updates on startup
        self.check_for_updates()

    # ---- update checking -----------------------------------------------
    def check_for_updates(self, manifest_url: str | None = None, fetcher=None):
        """Check a release manifest in the background; open the modal if newer.

        Returns the ``UpdateChecker`` that was started, or ``None`` when no
        manifest URL is configured (nothing is checked and no modal appears).
        """
        url = (manifest_url if manifest_url is not None else UPDATE_URL) or ""
        url = url.strip()
        if not url:
            return None
        checker = UpdateChecker(self)
        checker.available.connect(self.show_update_dialog)
        self._update_checker = checker
        checker.check(url, CURRENT_VERSION, fetcher=fetcher)
        return checker

    def show_update_dialog(self, info):
        """Present the in-app update card over the panel (Later/X just close)."""
        if self._update_dialog is not None:
            return self._update_dialog
        dialog = UpdateDialog(info, installer=self._launch_downloaded_update,
                              parent=self.panel)

        def _done(*_):
            self._update_dialog = None
        dialog.finished.connect(_done)
        self._update_dialog = dialog
        dialog.open()
        return dialog

    def _launch_downloaded_update(self, info, downloaded_path: str):
        """Hand the verified download to the OS (starts the installer)."""
        import subprocess
        if not os.path.exists(downloaded_path):
            raise RuntimeError("the downloaded update file is missing")
        try:
            subprocess.Popen([downloaded_path], cwd=os.path.dirname(downloaded_path))
        except OSError as exc:
            raise RuntimeError(f"could not start the downloaded update ({exc})") from exc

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

    def _choose_calibration_preset(self):
        """Ask how to calibrate.

        Returns ``(templates, meta)`` to use a preset, ``None`` for a full
        calibration that learns the pieces from the board, or ``False`` when
        the user cancels.
        """
        presets = self.preset_mgr.list_presets()
        full = "Full calibration (learn the pieces from the board)"
        save_item = "Save current calibration as a preset…"
        can_save = getattr(self.recognizer, "learned", False)
        if not presets and not can_save:
            return None
        items = [full] + [f"Use preset: {p.name}" for p in presets]
        if can_save:
            items.append(save_item)
        choice, ok = QInputDialog.getItem(
            self.panel, "Calibration method",
            "How should the pieces be calibrated?\n"
            "Presets skip learning, so the board may show any position.",
            items, 0, False)
        if not ok:
            return False
        if choice == full:
            return None
        if choice == save_item:
            self._save_current_as_preset()
            return False
        name = choice[len("Use preset: "):]
        loaded = self.preset_mgr.load_preset(name)
        if loaded is None:
            QMessageBox.warning(self.panel, "Preset failed",
                                f"Could not load the preset “{name}”.\n\n"
                                "Choose another preset or do a full calibration.")
            return None
        return loaded

    def _save_current_as_preset(self):
        """Store the current calibration so other sites/themes can reuse it."""
        name, ok = QInputDialog.getText(
            self.panel, "Save preset",
            "Name for this preset (e.g. “chess.com – green board”):")
        name = (name or "").strip()
        if not ok or not name:
            return
        if self.preset_mgr.save_as_preset(self.recognizer, name):
            self.panel.set_status(
                f"Preset “{name}” saved. Pick it next time instead of calibrating.",
                "ok")
        else:
            self.panel.set_status(f"Could not save the preset “{name}”.", "warn")

    def _ask_turn(self, default: bool):
        """Ask whose turn it is; returns chess.WHITE/BLACK or None if cancelled."""
        label, ok = QInputDialog.getItem(
            self.panel, "Side to move", "Whose turn is it?",
            ["White", "Black"], 0 if default == chess.WHITE else 1, False)
        if not ok:
            return None
        return chess.WHITE if label == "White" else chess.BLACK

    def start_calibration(self):
        if self.calibrating:
            return
        choice = self._choose_calibration_preset()
        if choice is False:
            return
        self._calib_use_preset = choice
        if choice is not None:
            self.panel.set_status(
                f"Preset '{choice[1].name}': drag a box around the board (any "
                "position), then pick the colour at the bottom.", "info")
        else:
            self.panel.set_status(
                "Calibration: drag a box around the board (borders and margins are "
                "trimmed) while it shows the "
                "STARTING position, then choose which colour is at the bottom.", "info")

        self.calibrating = True
        self._stop_watching()
        self.overlay.set_arrows([])
        self.overlay.set_verdict(None)
        self.cal_overlay = CalibrationOverlay()
        self.cal_overlay.rect_selected.connect(self._calibration_rect)
        self.cal_overlay.cancelled.connect(self._calibration_cancelled)
        self.cal_overlay.show()
        self.cal_overlay.raise_()
        self.cal_overlay.activateWindow()

    def _calibration_cancelled(self):
        self.calibrating = False
        self._calib_use_preset = None
        if self.cal_overlay is not None:
            self.cal_overlay.close()
            self.cal_overlay = None
        if self.recognizer is None:
            self.panel.set_status("Calibration cancelled — no saved calibration yet.", "warn")
        else:
            self.panel.set_status("Calibration cancelled — keeping previous calibration.", "warn")
            self._resume_watching()

    def _calibration_rect(self, rect: QRect):
        # Close the always-on-top calibration sheet first; otherwise it can
        # cover the orientation dialog on Windows.
        if self.cal_overlay is not None:
            self.cal_overlay.close()
            self.cal_overlay = None
        bottom, ok = QInputDialog.getItem(
            self.panel, "Board orientation",
            "Which colour is at the bottom of the board?", ["White", "Black"], 0, False)
        if not ok:
            self._calibration_cancelled()
            return
        self.overlay.setVisible(False)
        panel_was_visible = self.panel.isVisible()
        self.panel.setVisible(False)
        QApplication.processEvents()
        time.sleep(0.2)
        screen = (QApplication.screenAt(rect.center())
                  or QApplication.primaryScreen())
        dpr = float(screen.devicePixelRatio()) if screen else 1.0
        px, py, pw, ph = logical_rect_to_physical(
            (rect.x(), rect.y(), rect.width(), rect.height()))
        try:
            # Use a settled frame: a cursor, hover highlight or the board's own
            # animation would otherwise be baked into the learned templates.
            frames = capture_settled(
                lambda: grab_screen(px, py, pw, ph),
                want=3, minimum=2, timeout=1.5)
            image = frames[-1]
        except Exception as exc:
            self.calibrating = False
            self.panel.setVisible(panel_was_visible)
            self.overlay.setVisible(self.panel.overlay_chk.isChecked())
            self.panel.set_status(f"Screen capture failed: {exc}", "error")
            QMessageBox.warning(
                self.panel, "Screen capture failed",
                f"{exc}\n\nKeep the board visible on one screen and calibrate again.")
            self._resume_watching()
            return
        finally:
            self.panel.setVisible(panel_was_visible)
            self.overlay.setVisible(self.panel.overlay_chk.isChecked())

        def fail(title: str, message: str):
            self.calibrating = False
            self.cal_overlay = None
            self.panel.setVisible(panel_was_visible)
            self.overlay.setVisible(self.panel.overlay_chk.isChecked())
            self.panel.set_status(message.splitlines()[0], "warn")
            QMessageBox.warning(self.panel, title, message)
            self._resume_watching()

        chosen = chess.BLACK if bottom == "Black" else chess.WHITE
        note = None
        board = None
        try:
            board_box = fit_board_rect(image)
            detected = detect_bottom_color(image, board_box)
            flipped = chosen == chess.BLACK
            if detected is not None and detected != chosen:
                flipped = detected == chess.BLACK
                wanted = "White" if chosen == chess.WHITE else "Black"
                actual = "White" if detected == chess.WHITE else "Black"
                note = (f"Orientation corrected: {actual} is at the bottom, "
                        f"not {wanted}.")

            rec = Recognizer(Geometry(px, py, pw, ph), flipped=flipped, dpr=dpr)

            if self._calib_use_preset is not None:
                # Preset: templates are known, so the board may show any
                # position. Only the grid and the side to move are needed.
                templates, meta = self._calib_use_preset
                apply_preset_to_recognizer(rec, templates, meta, flipped)
                rec.board_rect = (board_box[0] / image.shape[1],
                                  board_box[1] / image.shape[0],
                                  board_box[2] / image.shape[1],
                                  board_box[3] / image.shape[0])
                board = self._preset_board(rec, image)
                if board is None:
                    self._calibration_cancelled()
                    return
            else:
                # Full calibration: learn templates from the starting position
                rec.learn_from_start(image, board_rect=board_box)

            self._sync_display(rec)
            observed = rec.classify_image(image)
            mismatches = square_diff(chess.Board(), observed)
            unknown = sum(1 for value in observed.values() if value == OBS_UNKNOWN)
        except Exception as exc:
            fail("Calibration failed",
                 f"The captured box could not be read as a chess board ({exc}).\n\n"
                 "Keep the whole board visible on one screen and drag the box "
                 "around it again.")
            return
        if board is None and (mismatches or unknown):
            detail = []
            if mismatches:
                detail.append(f"{mismatches} squares don't match the starting position")
            if unknown:
                detail.append(f"{unknown} squares couldn't be read")
            fail("Start position not recognised",
                 "The board was read, but " + " and ".join(detail) + ".\n\n"
                 "Set the board to the initial position, keep the whole board "
                 "inside the box (a small border or margin is fine), then press "
                 "Calibrate again.")
            return
        saved, save_error = True, None
        try:
            rec.save(CALIB_PATH)
        except Exception as exc:
            saved, save_error = False, exc
        self.calibrating = False
        self._calib_use_preset = None
        self.recognizer = rec
        self._activate(rec, board if board is not None else chess.Board())
        if not saved:
            self.panel.set_status(
                f"Calibration works, but it could not be saved ({save_error}).",
                "warn")
        elif note:
            self.panel.set_status(f"Calibration saved. {note}", "ok")
        else:
            self.panel.set_status("Calibration saved. Watching the board…", "ok")

    def _preset_board(self, rec: Recognizer, image):
        """Position shown on screen when calibrating with a preset.

        Presets know the pieces but not the board rectangle or the game, so the
        grid is fitted from the capture and the side to move is derived from the
        recognised position (asking only when it cannot be inferred). Returns
        None when the user cancels the side-to-move question.
        """
        cells = rec.classify_cells(image)
        observed = rec.observed_from_cells(cells, rec.flipped)
        unknown = sum(1 for v in observed.values() if v == OBS_UNKNOWN)
        if unknown:
            raise CaptureError(f"Couldn't read {unknown} squares")
        start = board_from_observed(observed, chess.WHITE)
        if start.board_fen() == chess.Board().board_fen():
            return chess.Board()
        res = resolve_board(rec, [cells, cells, cells], None,
                            ask_turn=self._ask_turn)
        if res is None:
            return None
        rec.flipped = res.flipped
        return res.board

    def _sync_display(self, rec: Recognizer):
        """Recompute the overlay rectangle from the physical board geometry."""
        bg = rec.board_geometry()
        lx, ly, lw, lh = physical_rect_to_logical((bg.x, bg.y, bg.w, bg.h))
        rec.display = Geometry(int(lx), int(ly), max(1, int(lw)), max(1, int(lh)))

    def _activate(self, rec: Recognizer, board):
        self.recognizer = rec
        self._refresh_scale(rec)
        self._sync_display(rec)
        self.overlay.set_board(rec.display_geometry(), rec.flipped)
        self._park_panel(rec.display_geometry())
        self._setup_capture_exclusion()
        if board is None:
            board = self._auto_board(rec)
        self.panel.set_board(board, rec.flipped)
        self._last_fen = board.fen()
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

    def _capture_cells(self, rec: Recognizer):
        """Grab settled frames and classify each once (orientation-neutral)."""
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
            time.sleep(0.08)                     # let the compositor update
        try:
            frames = capture_settled(rec.capture, timeout=3.0)
        finally:
            if hide_overlay:
                self.overlay.setVisible(self.panel.overlay_chk.isChecked())
            if hide_panel and panel_was_visible:
                self.panel.setVisible(True)
            if hide_overlay or hide_panel:
                QApplication.processEvents()
        return [rec.classify_cells(frame) for frame in frames]

    def _apply_orientation(self, rec: Recognizer, flipped: bool):
        if flipped == rec.flipped:
            return
        rec.flipped = flipped
        self.overlay.set_board(rec.display_geometry(), flipped)
        side = "Black" if flipped else "White"
        self.panel.set_status(f"Board orientation: {side} at the bottom.", "info")
        try:
            rec.save(CALIB_PATH)
        except Exception:
            pass

    def _resolve_board_from_cells(self, cells_list: list, reference=None,
                                  allow_dialog: bool = True,
                                  dialog_title: str = "Sync from screen",
                                  dialog_prompt: str = "Whose turn is it right now?"):
        """Resolve frames to a board, asking only when the turn is ambiguous.

        A position reachable from the tracked board is replayed exactly; a
        forced side to move needs no question; a genuine jump asks the user
        (unless automatic resync, which refuses to guess).
        """
        rec = self.recognizer

        def ask(default_turn):
            item, ok = QInputDialog.getItem(
                self.panel, dialog_title, dialog_prompt, ["White", "Black"],
                0 if default_turn == chess.WHITE else 1, False)
            if not ok:
                return None
            return chess.WHITE if item == "White" else chess.BLACK

        resolved = resolve_board(rec, cells_list, reference,
                                 ask if allow_dialog else None)
        if resolved is None:
            return None
        self._apply_orientation(rec, resolved.flipped)
        return resolved.board

    def _auto_board(self, rec: Recognizer):
        """Startup with saved calibration: figure out whether a game is underway."""
        self._pending_status = None
        start = chess.Board()
        try:
            cells = self._capture_cells(rec)
            board = self._resolve_board_from_cells(
                cells, reference=start, allow_dialog=True,
                dialog_title="Game in progress",
                dialog_prompt="A position was found on screen. Whose turn is it?")
        except Exception as exc:
            self._pending_status = (f"Couldn't read the board on screen: {exc}", "warn")
            QTimer.singleShot(1500, self._auto_resync)   # one automatic retry
            return start
        if board is None:
            return start
        if board.fen() != start.fen():
            side = "White" if board.turn == chess.WHITE else "Black"
            self._pending_status = (f"Detected {side} to move from the screen.", "ok")
        return board

    def sync_from_screen(self):
        if self.calibrating or self._syncing:
            return
        if self.recognizer is None:
            self.panel.set_status(
                "Calibrate first — there is no board to sync from yet.", "warn")
            return
        self._syncing = True
        try:
            reference = None
            if self.worker is not None:
                try:
                    reference = self.worker.board.copy()
                except Exception:
                    reference = None
            self.panel.set_status("Reading the board from the screen…", "info")
            QApplication.processEvents()
            was_watching = self.timer.isActive()
            if was_watching:
                self.timer.stop()
            try:
                cells = self._capture_cells(self.recognizer)
                board = self._resolve_board_from_cells(cells, reference=reference,
                                                       allow_dialog=True)
            except CaptureError as exc:
                self.panel.set_status(str(exc), "warn")
                return
            except Exception as exc:
                self.panel.set_status(f"Sync failed: {exc}", "warn")
                return
            finally:
                if was_watching and self.worker is not None and not self.paused:
                    self.timer.start(POLL_MS)
            if board is None:
                self.panel.set_status(
                    "Sync cancelled — the tracked board was kept.", "info")
                return
            self._restart_worker(board)
            self.overlay.set_verdict(None)
            self.panel.set_board(board, self.recognizer.flipped)
            self.panel.set_status(f"Synced: {board.fen()}", "ok")
            self._resync_times.clear()          # a manual sync resets the budget
        finally:
            self._syncing = False

    def reset_and_auto_sync(self):
        """Reset the chessboard to starting position, then auto-sync from screen.

        Useful when the tracked position gets out of sync with the actual board.
        Resets the internal board state, then captures the current screen position
        and updates the worker and panel accordingly.
        """
        if self.recognizer is None:
            self.panel.set_status(
                "Calibrate first — there is no board to reset yet.", "warn")
            return
        # Reset the worker's internal board to the starting position
        self.worker.reset_board(chess.Board())
        self.panel.set_status("Board reset — syncing from screen…", "info")
        # Perform sync from screen (reuse the sync logic)
        if self.worker is not None:
            reference = None
            try:
                reference = self.worker.board.copy()
            except Exception:
                reference = None
        self._syncing = True
        try:
            self.panel.set_status("Reading the board from the screen…", "info")
            QApplication.processEvents()
            was_watching = self.timer.isActive()
            if was_watching:
                self.timer.stop()
            try:
                cells = self._capture_cells(self.recognizer)
                board = self._resolve_board_from_cells(cells, reference=reference,
                                                       allow_dialog=True)
            except Exception as exc:
                self.panel.set_status(f"Sync failed: {exc}", "warn")
                return
            finally:
                if was_watching and self.worker is not None and not self.paused:
                    self.timer.start(POLL_MS)
            if board is None:
                self.panel.set_status(
                    "Sync cancelled — the tracked board was kept.", "info")
                self._syncing = False
                return
            self._restart_worker(board)
            self.overlay.set_verdict(None)
            self.panel.set_board(board, self.recognizer.flipped)
            self.panel.set_status(f"Synced: {board.fen()}", "ok")
            self._resync_times.clear()          # a manual sync resets the budget
        finally:
            self._syncing = False

    def _auto_resync(self):
        """Recover when the tracker cannot explain what is on the screen.

        This is what makes an opponent's single move come through even after a
        missed frame: the position is re-read with multi-frame consensus and
        the worker restarts from it — no dialog, no button.
        """
        if self.paused or self.calibrating or self._syncing or self.recognizer is None:
            return
        now = time.time()
        if now - self._auto_sync_at < 3.0:          # don't hammer the capture
            return
        self._auto_sync_at = now
        self._resync_times = [t for t in self._resync_times if now - t < 30.0]
        if len(self._resync_times) >= 3:
            self._note(
                "Auto-sync keeps losing the board — press “Sync from screen” or "
                "recalibrate, and check which colour is at the bottom.", "warn")
            return
        reference = None
        try:
            if self.worker is not None:
                reference = self.worker.board.copy()
        except Exception:
            reference = None
        was_watching = self.timer.isActive()
        if was_watching:
            self.timer.stop()
        try:
            cells = self._capture_cells(self.recognizer)
            board = self._resolve_board_from_cells(cells, reference=reference,
                                                   allow_dialog=False)
        except CaptureError as exc:
            self._note(f"Auto-sync couldn't read the board: {exc}")
            return
        except Exception as exc:
            self._note(f"Auto-sync failed: {exc}")
            return
        finally:
            if was_watching and self.worker is not None:
                self.timer.start(POLL_MS)
        if board is None:
            self._note(
                "Couldn't tell whose turn it is from the screen — press “Sync "
                "from screen” once (to confirm the side to move).")
            return
        self._restart_worker(board)
        self.overlay.set_verdict(None)
        self.panel.set_board(board, self.recognizer.flipped)
        self._resync_times.append(time.time())
        side = "White" if board.turn == chess.WHITE else "Black"
        self.panel.set_status(f"Auto-synced the position — {side} to move.", "ok")

    # ---- capture exclusion ---------------------------------------------
    def _setup_capture_exclusion(self):
        """Hide the overlay from screen capture so arrows never pollute recognition."""
        self.overlay.setVisible(self.panel.overlay_chk.isChecked())
        ok = self.overlay.apply_capture_exclusion()
        if ok and self.recognizer is not None:
            g = self.recognizer.display_geometry()          # logical (Qt)
            patch = QRect(g.x + max(2, g.w // 40), g.y + max(2, g.h // 40),
                          min(70, g.w // 4), min(70, g.h // 4))
            self.overlay.set_test_patch(patch)
            self.overlay.raise_()
            QApplication.processEvents()
            time.sleep(0.25)
            QApplication.processEvents()
            try:
                px, py, pw, ph = logical_rect_to_physical(
                    (patch.x(), patch.y(), patch.width(), patch.height()))
                img = grab_screen(px, py, pw, ph)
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
        self.worker.resync_needed.connect(self._auto_resync)
        self.worker.analysis_ready.connect(self._on_analysis)
        self.worker.verdict_ready.connect(self._on_verdict)
        self.worker.error.connect(lambda m: self.panel.set_status(m, "error"))
        self.worker.start()
        self._set_paused(False, announce=False)
        self.timer.start(POLL_MS)

    def _stop_watching(self):
        self.timer.stop()
        if self.worker is not None:
            self.worker.stop()
            self.worker = None

    def _resume_watching(self):
        """Restore live tracking after a failed/cancelled calibration."""
        if self.recognizer is None:
            return
        if self.worker is None:
            was_paused = self.paused
            board = chess.Board(self._last_fen)
            self._restart_worker(board)
            if was_paused:
                self._set_paused(True, announce=False)
        elif not self.paused and not self.timer.isActive():
            self.timer.start(POLL_MS)

    def _set_paused(self, paused: bool, announce: bool = True):
        self.paused = paused
        self.panel.set_paused(paused)
        if paused:
            self.timer.stop()
            self.overlay.set_arrows([])
            if announce:
                self.panel.set_status("Paused — arrows hidden.", "info")
        elif self.worker is not None:
            self.timer.start(POLL_MS)
            if announce:
                self.panel.set_status("Watching the board…", "ok")

    def _analyse_now(self):
        if self.worker is not None:
            self.worker.request_analysis()

    # ---- polling --------------------------------------------------------
    def _poll(self):
        if self.paused or self.worker is None or self.recognizer is None:
            return
        if self.panel.isVisible() and self._panel_covers_board(self.recognizer):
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
        if rec.display is not None:
            # The board keeps its Qt-logical position/size when Windows changes
            # scaling, so map that logical rect back to physical capture pixels.
            # This also works on scaled monitors with non-zero/negative origins,
            # where scaling the old physical origin around zero would drift.
            lx, ly, lw, lh = logical_rect_to_physical(
                (rec.display.x, rec.display.y, rec.display.w, rec.display.h))
            rec.geometry = Geometry(int(lx), int(ly), max(1, int(lw)),
                                    max(1, int(lh)))
        else:
            rec.geometry = rec.rescaled(dpr)
        rec.dpr = dpr
        self._sync_display(rec)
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
        self._last_fen = fen
        flipped = self.recognizer.flipped if self.recognizer is not None else False
        self.panel.set_board(chess.Board(fen), flipped)

    def _on_orientation(self, flipped: bool):
        if self.recognizer is not None:
            self.overlay.set_board(self.recognizer.display_geometry(), flipped)
            # Mirror the mini-board immediately, not just on the next move.
            self.panel.set_board(chess.Board(self._last_fen), flipped)
        if self.worker is not None and self._mode() == "auto":
            # Auto side is the side at the bottom; re-analyse with the new side.
            self.worker.request_analysis()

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
