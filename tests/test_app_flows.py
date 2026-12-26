"""App-level flows around calibration cancel/failure, sync and panel hiding."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import chess
import numpy as np
import pytest
from PySide6.QtCore import QRect, QTimer
from PySide6.QtWidgets import QApplication

import main as app_main
from chess_overlay.capture import CaptureError
from chess_overlay.recognizer import Geometry


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class DummyWorker:
    def __init__(self, engine_path, recognizer, parent=None):
        self.engine_path = engine_path
        self.recognizer = recognizer
        self.board = None
        self.started = False
        self.stopped = False
        self.settings = {}
        for name in ("status", "board_changed", "analysis_ready", "verdict_ready",
                     "orientation_changed", "calibration_changed", "resync_needed",
                     "error"):
            setattr(self, name, _Signal())

    def reset_board(self, board):
        self.board = board.copy()

    def update_settings(self, **kwargs):
        self.settings.update(kwargs)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def request_analysis(self):
        self.analysis_requested = True

    def feed(self, image):
        pass


@pytest.fixture
def coach(qapp, monkeypatch):
    monkeypatch.setattr(app_main, "CoachWorker", DummyWorker)
    monkeypatch.setattr(app_main.CoachApp, "_startup", lambda self: None)
    # Keep app-level tests offline: no manifest check during construction.
    monkeypatch.setattr(app_main, "UPDATE_URL", "")
    # Never block on a modal dialog: answer each chooser with its first item
    # (preset chooser -> full calibration; orientation -> White).
    monkeypatch.setattr(app_main.QInputDialog, "getItem",
                        staticmethod(lambda *a, **k: (a[3][0], True)))
    monkeypatch.setattr(app_main.CoachApp, "_setup_capture_exclusion",
                        lambda self: setattr(self, "needs_hide", False))
    app = app_main.CoachApp("engine/stockfish.exe")
    app.hotkey_timer.stop()
    yield app
    app.timer.stop()
    app.hotkey_timer.stop()
    if app.worker is not None:
        app.worker.stop()
        app.worker = None
    if app.cal_overlay is not None:
        app.cal_overlay.close()
        app.cal_overlay = None
    app.panel.close()
    app.overlay.close()
    qapp.processEvents()


def test_calibration_cancel_resumes_watching_and_keeps_the_status(coach):
    board = chess.Board()
    board.push_uci("e2e4")
    coach.recognizer = object()
    coach._last_fen = board.fen()
    coach._restart_worker(board)
    timer = coach.timer
    QTimer.singleShot(0, lambda: None)

    coach.start_calibration()
    assert coach.calibrating and coach.worker is None
    assert not timer.isActive()

    coach._calibration_cancelled()
    assert not coach.calibrating and coach.cal_overlay is None
    assert isinstance(coach.worker, DummyWorker) and coach.worker.started
    assert coach.worker.board.fen() == board.fen()
    assert timer.isActive() and not coach.paused
    assert "cancelled" in coach.panel.status.text()


def test_calibration_cancel_restores_a_paused_session(coach):
    coach.recognizer = object()
    coach._last_fen = chess.Board().fen()
    coach.paused = True
    coach.start_calibration()
    coach._calibration_cancelled()

    assert coach.paused is True
    assert not coach.timer.isActive()
    assert coach.panel.pause_btn.isChecked()
    assert "cancelled" in coach.panel.status.text()


def test_calibration_capture_failure_restores_panel_overlay_and_watching(
        coach, monkeypatch, qapp):
    warnings = []
    monkeypatch.setattr(app_main.QInputDialog, "getItem",
                        staticmethod(lambda *a, **k: ("White", True)
                                     if "bottom" in a[2] else (a[3][0], True)))
    monkeypatch.setattr(app_main.QMessageBox, "warning",
                        staticmethod(lambda *a, **k: warnings.append(a)))
    monkeypatch.setattr(app_main, "logical_rect_to_physical",
                        lambda rect: tuple(int(v) for v in rect))
    monkeypatch.setattr(app_main, "capture_settled",
                        lambda *a, **k: (_ for _ in ()).throw(
                            CaptureError("screen locked")))
    coach.recognizer = object()
    coach.paused = False
    coach.start_calibration()

    coach._calibration_rect(QRect(20, 20, 400, 400))

    assert not coach.calibrating and coach.cal_overlay is None
    assert isinstance(coach.worker, DummyWorker) and coach.worker.started
    assert coach.timer.isActive()
    assert coach.panel.isVisible()
    assert coach.overlay.isVisible() == coach.panel.overlay_chk.isChecked()
    assert "Screen capture failed" in coach.panel.status.text()
    assert warnings


def test_bad_calibration_start_position_fails_cleanly_and_resumes(
        coach, monkeypatch, qapp):
    warnings = []
    monkeypatch.setattr(app_main.QInputDialog, "getItem",
                        staticmethod(lambda *a, **k: ("White", True)
                                     if "bottom" in a[2] else (a[3][0], True)))
    monkeypatch.setattr(app_main.QMessageBox, "warning",
                        staticmethod(lambda *a, **k: warnings.append(a)))
    monkeypatch.setattr(app_main, "logical_rect_to_physical",
                        lambda rect: tuple(int(v) for v in rect))
    monkeypatch.setattr(app_main, "capture_settled",
                        lambda *a, **k: [np.full((400, 400, 3), 120, np.uint8)])
    coach.recognizer = object()
    coach.paused = False
    coach.start_calibration()

    coach._calibration_rect(QRect(20, 20, 400, 400))

    assert not coach.calibrating
    assert isinstance(coach.worker, DummyWorker) and coach.worker.started
    assert "match the starting position" in coach.panel.status.text()
    assert "not recognised" in warnings[-1][1]


def test_sync_cancel_keeps_the_tracked_board_and_resumes_polling(
        coach, monkeypatch):
    board = chess.Board()
    board.push_uci("e2e4")
    coach.recognizer = object()
    coach._restart_worker(board)
    worker = coach.worker
    monkeypatch.setattr(coach, "_capture_cells", lambda rec: [])
    monkeypatch.setattr(coach, "_resolve_board_from_cells",
                        lambda *a, **k: None)

    coach.sync_from_screen()

    assert "cancelled" in coach.panel.status.text()
    assert coach.worker is worker and not worker.stopped
    assert coach.timer.isActive() and not coach._syncing


def test_sync_capture_error_restores_polling_and_status(coach, monkeypatch):
    coach.recognizer = object()
    coach._restart_worker(chess.Board())
    worker = coach.worker

    def boom(rec):
        raise CaptureError("board partly off-screen")

    monkeypatch.setattr(coach, "_capture_cells", boom)
    coach.sync_from_screen()

    assert "off-screen" in coach.panel.status.text()
    assert coach.worker is worker and coach.timer.isActive()
    assert not coach._syncing


def test_auto_resync_refuses_to_guess_and_does_not_restart_worker(
        coach, monkeypatch):
    coach.recognizer = object()
    coach._restart_worker(chess.Board())
    worker = coach.worker
    monkeypatch.setattr(coach, "_capture_cells", lambda rec: [])
    monkeypatch.setattr(coach, "_resolve_board_from_cells",
                        lambda *a, **k: None)
    coach._auto_resync()

    assert coach.worker is worker and not worker.stopped
    assert not coach._resync_times
    assert "whose turn" in coach.panel.status.text().lower()


def test_sync_dialog_paused_by_hotkey_does_not_restart_polling(coach, monkeypatch):
    coach.recognizer = object()
    coach._restart_worker(chess.Board())
    monkeypatch.setattr(coach, "_capture_cells", lambda rec: [])

    def resolve_then_pause(*a, **k):
        coach._set_paused(True)
        return None

    monkeypatch.setattr(coach, "_resolve_board_from_cells", resolve_then_pause)
    coach.sync_from_screen()

    assert coach.paused is True
    assert not coach.timer.isActive()
    assert not coach._syncing
    assert "cancelled" in coach.panel.status.text()


def test_display_scale_change_remaps_board_on_an_offset_monitor(coach, monkeypatch):
    from chess_overlay.recognizer import Recognizer

    logical = Geometry(2000, 100, 300, 200)
    physical_after = Geometry(2040, 150, 450, 300)
    rec = Recognizer(Geometry(2000, 100, 300, 200), False, dpr=1.5)
    rec.display = logical
    rec.save = lambda path: None

    class Screen:
        def devicePixelRatio(self):
            return 1.5

    monkeypatch.setattr(app_main.QApplication, "screenAt",
                        staticmethod(lambda point: Screen()))
    monkeypatch.setattr(app_main, "logical_rect_to_physical",
                        lambda rect: (2040, 150, 450, 300))
    monkeypatch.setattr(app_main, "physical_rect_to_logical",
                        lambda rect: (2000, 100, 300, 200))

    # Saved from a 1.0x session on a secondary monitor whose physical origin
    # is not logical * dpr: scaling the old physical x around zero would drift.
    rec.geometry = Geometry(2000, 100, 300, 200)
    rec.dpr = 1.0
    coach.recognizer = rec
    coach._refresh_scale(rec)

    assert rec.dpr == 1.5
    assert rec.geometry == physical_after
    assert rec.display_geometry() == logical
    assert "scaling changed" in coach.panel.status.text().lower()


def test_poll_ignores_the_panel_when_it_is_hidden(coach, monkeypatch):
    class _Rec:
        def display_geometry(self):
            return Geometry(0, 0, 800, 600)

    monkeypatch.setattr(coach, "_refresh_scale", lambda rec: None)

    def fail_capture(rec):
        raise CaptureError("test capture reached")

    monkeypatch.setattr(coach, "_grab_board", fail_capture)
    coach.recognizer = _Rec()
    coach.worker = DummyWorker("", coach.recognizer)
    coach.paused = False
    coach.panel.move(10, 10)
    coach.panel.hide()
    coach.panel.set_status("", "info")
    coach._poll()
    assert "test capture reached" in coach.panel.status.text()

    coach.panel.show()
    coach.panel.set_status("", "info")
    coach._poll()
    assert "panel covers the board" in coach.panel.status.text()


# ---- preset calibration ------------------------------------------------------

def _preset_from_synth():
    """Templates + meta as if a bundled preset had been chosen."""
    from chess_overlay.presets import PresetMeta
    from synth import make_recognizer
    rec = make_recognizer(640)
    return dict(rec.templates), PresetMeta(name="synth", site="test",
                                          empty_limit=rec.empty_limit)


def _answer_dialogs(monkeypatch, bottom="White", turn="White"):
    warnings = []

    def fake_get_item(parent, title, label, items, current=0, editable=False):
        if "bottom" in label:
            return bottom, True
        if "turn" in label:
            return turn, True
        raise AssertionError(f"unexpected dialog: {title} / {label}")

    monkeypatch.setattr(app_main.QInputDialog, "getItem", staticmethod(fake_get_item))
    monkeypatch.setattr(app_main.QMessageBox, "warning",
                        staticmethod(lambda *a, **k: warnings.append(a)))
    return warnings


def test_preset_calibration_reads_a_midgame_position(coach, monkeypatch, tmp_path, qapp):
    """A preset needs no starting position: any on-screen position is read."""
    import synth
    monkeypatch.setattr(app_main, "CALIB_PATH", str(tmp_path / "board"))
    preset = _preset_from_synth()
    monkeypatch.setattr(app_main.CoachApp, "_choose_calibration_preset",
                        lambda self: preset)
    _answer_dialogs(monkeypatch, bottom="White", turn="Black")
    monkeypatch.setattr(app_main, "logical_rect_to_physical",
                        lambda rect: tuple(int(v) for v in rect))

    midgame = chess.Board()
    for san in ("e4", "e5", "Nf3"):
        midgame.push_san(san)
    image = synth.render(midgame, 640, flipped=False)
    monkeypatch.setattr(app_main, "capture_settled", lambda *a, **k: [image])
    coach.recognizer = object()
    coach.paused = False

    coach.start_calibration()
    coach._calibration_rect(QRect(0, 0, 640, 640))

    assert coach.recognizer is not None and coach.recognizer is not object()
    assert isinstance(coach.worker, DummyWorker) and coach.worker.started
    got = coach.worker.board
    assert got.board_fen() == midgame.board_fen()
    assert got.turn == chess.BLACK
    assert (tmp_path / "board.json").exists() and (tmp_path / "board.npz").exists()


def test_preset_calibration_start_position_needs_no_turn_dialog(coach, monkeypatch, tmp_path, qapp):
    import synth
    monkeypatch.setattr(app_main, "CALIB_PATH", str(tmp_path / "board"))
    preset = _preset_from_synth()
    monkeypatch.setattr(app_main.CoachApp, "_choose_calibration_preset",
                        lambda self: preset)
    _answer_dialogs(monkeypatch, bottom="White")
    monkeypatch.setattr(app_main.CoachApp, "_ask_turn",
                        lambda self, default: (_ for _ in ()).throw(AssertionError("asked")))
    monkeypatch.setattr(app_main, "logical_rect_to_physical",
                        lambda rect: tuple(int(v) for v in rect))
    monkeypatch.setattr(app_main, "capture_settled",
                        lambda *a, **k: [synth.render(chess.Board(), 640)])
    coach.recognizer = object()
    coach.paused = False

    coach.start_calibration()
    coach._calibration_rect(QRect(0, 0, 640, 640))

    assert isinstance(coach.worker, DummyWorker)
    assert coach.worker.board.fen() == chess.Board().fen()


def test_preset_choice_cancel_leaves_everything_untouched(coach, monkeypatch):
    monkeypatch.setattr(app_main.CoachApp, "_choose_calibration_preset",
                        lambda self: False)
    coach.recognizer = object()
    coach.start_calibration()
    assert not coach.calibrating and coach.cal_overlay is None


def test_save_current_calibration_as_preset(coach, monkeypatch, tmp_path):
    from chess_overlay.presets import PresetManager
    from synth import make_recognizer
    coach.preset_mgr = PresetManager(builtin_dir=str(tmp_path / "b"),
                                     user_dir=str(tmp_path / "u"))
    coach.recognizer = make_recognizer(640)

    def fake_get_item(parent, title, label, items, current=0, editable=False):
        assert any("Save current calibration" in i for i in items)
        return "Save current calibration as a preset…", True

    monkeypatch.setattr(app_main.QInputDialog, "getItem", staticmethod(fake_get_item))
    monkeypatch.setattr(app_main.QInputDialog, "getText",
                        staticmethod(lambda *a, **k: ("My chess.com theme", True)))

    choice = coach._choose_calibration_preset()
    assert choice is False
    names = [p.name for p in coach.preset_mgr.list_presets()]
    assert names == ["My chess.com theme"]
    assert "saved" in coach.panel.status.text().lower()


# ---- Reset wiring + in-app update modal -----------------------------------
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _pump_until(app, condition, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


def _update_server(routes):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = routes.get(self.path, (404, b"not found"))
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_reset_button_emits_signal_and_reaches_app_handler(coach, qapp):
    emitted = []
    coach.panel.reset_requested.connect(lambda: emitted.append(1))
    coach.recognizer = None
    coach.panel.reset_btn.click()
    qapp.processEvents()
    assert emitted == [1]
    # The app's reset_and_auto_sync ran (it reports the missing calibration).
    assert "calibrate first" in coach.panel.status.text().lower()

    # The panel must not swallow the request itself (it has no worker).
    coach.panel.reset_board_requested()
    assert emitted == [1, 1]


def test_reset_without_calibration_reports_status_and_does_not_raise(coach, qapp):
    coach.recognizer = None
    coach.panel.reset_btn.click()
    qapp.processEvents()
    assert "calibrate first" in coach.panel.status.text().lower()


def test_no_update_modal_at_startup_without_manifest(coach, qapp, monkeypatch):
    monkeypatch.setattr(app_main, "UPDATE_URL", "")
    assert coach._update_dialog is None
    assert coach.check_for_updates() is None
    qapp.processEvents()
    assert coach._update_dialog is None


def test_check_for_updates_shows_modal_downloads_and_installs(coach, qapp, monkeypatch):
    payload = b"MZ fake installer payload"
    digest = hashlib.sha256(payload).hexdigest()
    manifest = json.dumps({
        "version": "1.4.2",
        "notes": "Faster board sync, improved engine arrows, and bug fixes.",
        "url": "files/ChessScreenCoach.exe",
        "sha256": digest,
        "whats_new": "notes.html",
    }).encode()
    server, base = _update_server({
        "/updates/manifest.json": (200, manifest),
        "/updates/files/ChessScreenCoach.exe": (200, payload),
    })
    try:
        checker = coach.check_for_updates(base + "/updates/manifest.json")
        assert checker is not None
        assert _pump_until(qapp, lambda: coach._update_dialog is not None)
        dialog = coach._update_dialog
        assert dialog.isVisible()
        assert dialog.title_label.text() == "Update available"
        assert dialog.version_label.text() == "v1.4.2"
        assert "Faster board sync" in dialog.notes_label.text()
        assert dialog.btn_later.text() == "Later"

        seen = {}

        def fake_installer(info, path):
            seen["state"] = dialog.state
            seen["status"] = dialog.status_label.text()
            with open(path, "rb") as handle:
                seen["bytes"] = handle.read()
            seen["url"] = info.url

        dialog.installer = fake_installer
        dialog.btn_update.click()
        assert dialog.state == "downloading"
        assert dialog.status_label.text() == "Downloading..."
        assert dialog.progress.isVisible()
        assert not dialog.btn_update.isEnabled()

        assert _pump_until(qapp, lambda: "state" in seen)
        assert seen["state"] == "installing"
        assert seen["status"] == "Installing..."
        assert seen["bytes"] == payload
        assert seen["url"] == base + "/updates/files/ChessScreenCoach.exe"
        qapp.processEvents()
        assert dialog.state == "done"
        assert _pump_until(qapp, lambda: coach._update_dialog is None, 4.0)
    finally:
        server.shutdown()


def test_check_for_updates_ignores_same_or_older_version(coach, qapp):
    manifest = json.dumps({"version": app_main.CURRENT_VERSION,
                           "notes": "current", "url": "x.exe"}).encode()
    server, base = _update_server({"/manifest.json": (200, manifest)})
    try:
        coach.check_for_updates(base + "/manifest.json")
        _pump_until(qapp, lambda: False, 0.4)
        assert coach._update_dialog is None
    finally:
        server.shutdown()


def test_update_modal_installer_failure_is_visible_and_retryable(coach, qapp):
    payload = b"installer bytes"
    manifest = json.dumps({"version": "1.4.2", "notes": "x",
                           "url": "app.exe"}).encode()
    server, base = _update_server({
        "/manifest.json": (200, manifest),
        "/app.exe": (200, payload),
    })
    try:
        coach.check_for_updates(base + "/manifest.json")
        assert _pump_until(qapp, lambda: coach._update_dialog is not None)
        dialog = coach._update_dialog

        def broken_installer(info, path):
            raise RuntimeError("installer refused to start")

        dialog.installer = broken_installer
        dialog.btn_update.click()
        assert _pump_until(qapp, lambda: dialog.state == "failed")
        assert "installer refused to start" in dialog.status_label.text()
        assert dialog.btn_update.text() == "Retry" and dialog.btn_update.isEnabled()
        dialog.btn_later.click()
        qapp.processEvents()
        assert coach._update_dialog is None
    finally:
        server.shutdown()
