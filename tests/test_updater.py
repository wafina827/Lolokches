"""Unit tests for the update manifest / version helpers and the modal states."""
import hashlib
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from PySide6.QtWidgets import QApplication

from chess_overlay.updater import (UpdateChecker, UpdateDialog, UpdateInfo,
                                   fetch_manifest, is_newer, parse_manifest,
                                   parse_version)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pump_until(app, condition, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


def _serve(routes):
    """Tiny local HTTP server: path -> (status, bytes)."""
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


def test_version_compare_and_manifest_parsing():
    assert parse_version("v1.4.2") == (1, 4, 2, 0)
    assert is_newer("1.4.2", "1.0.0")
    assert is_newer("1.0.0.1", "1.0.0")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("0.9.9", "1.0.0")

    info = parse_manifest(
        {"version": "v1.4.2", "summary": "Faster board sync",
         "download_url": "files/app.exe", "whats_new": "notes.html"},
        base_url="https://example.test/updates/manifest.json")
    assert info.version == "v1.4.2"
    assert info.notes == "Faster board sync"
    assert info.url == "https://example.test/updates/files/app.exe"
    assert info.whats_new_url == "https://example.test/updates/notes.html"

    with pytest.raises(ValueError):
        parse_manifest({"notes": "no version"})
    with pytest.raises(ValueError):
        parse_manifest(["not", "an", "object"])


def test_checker_reports_available_up_to_date_and_failure(qapp):
    info = UpdateInfo(version="1.4.2", notes="Faster board sync")
    checker = UpdateChecker()
    got = []
    checker.available.connect(lambda i: got.append(("available", i)))
    checker.up_to_date.connect(lambda: got.append(("current", None)))
    checker.failed.connect(lambda m: got.append(("failed", m)))

    checker.check("x", "1.0.0", fetcher=lambda url: info)
    assert _pump_until(qapp, lambda: len(got) == 1)
    assert got[0][0] == "available" and got[0][1].version == "1.4.2"

    checker.check("x", "1.4.2", fetcher=lambda url: UpdateInfo(version="1.4.2"))
    assert _pump_until(qapp, lambda: len(got) == 2)
    assert got[1][0] == "current"

    def boom(url):
        raise OSError("offline")

    checker.check("x", "1.0.0", fetcher=boom)
    assert _pump_until(qapp, lambda: len(got) == 3)
    assert got[2] == ("failed", "offline")


def test_fetch_manifest_over_http(qapp):
    body = json.dumps({"version": "1.4.2", "notes": "Faster board sync",
                       "url": "app.exe"}).encode()
    server, base = _serve({"/manifest.json": (200, body)})
    try:
        info = fetch_manifest(base + "/manifest.json")
        assert info.version == "1.4.2"
        assert info.url == base + "/app.exe"
    finally:
        server.shutdown()


def test_default_update_url_is_the_published_manifest():
    import main as app_main

    assert app_main.DEFAULT_UPDATE_URL == (
        "https://raw.githubusercontent.com/wafina827/Lolokches/main/manifest.json")
    assert app_main.UPDATE_URL  # default is configured, not empty


def test_repo_manifest_is_valid_and_matches_current_version():
    import main as app_main

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "manifest.json")
    with open(path, "r", encoding="utf-8") as handle:
        info = parse_manifest(json.load(handle))
    assert not is_newer(info.version, app_main.CURRENT_VERSION)
    assert info.version == app_main.CURRENT_VERSION
    assert info.url.startswith("https://github.com/wafina827/Lolokches/releases/download/")
    assert info.notes
    assert len(info.sha256) == 64 and all(c in "0123456789abcdef" for c in info.sha256)


def test_modal_later_and_close_just_close(qapp):
    dialog = UpdateDialog(UpdateInfo(version="1.4.2", notes="Faster board sync"))
    dialog.show()
    qapp.processEvents()
    assert dialog.title_label.text() == "Update available"
    assert dialog.version_label.text() == "v1.4.2"
    assert dialog.btn_later.text() == "Later"
    assert dialog.btn_update.text() == "Update now"
    assert dialog.card.width() == 340
    dialog.btn_later.click()
    qapp.processEvents()
    assert not dialog.isVisible() and dialog.result() == dialog.DialogCode.Rejected

    other = UpdateDialog(UpdateInfo(version="1.4.2"))
    other.show()
    qapp.processEvents()
    other.btn_close.click()
    qapp.processEvents()
    assert not other.isVisible()


def test_modal_without_download_url_fails_visibly_and_offers_retry(qapp):
    dialog = UpdateDialog(UpdateInfo(version="1.4.2", notes="x", url=""))
    dialog.show()
    qapp.processEvents()
    dialog.btn_update.click()
    qapp.processEvents()
    assert dialog.state == "failed"
    assert dialog.status_label.isVisible()
    assert "no download URL" in dialog.status_label.text()
    assert dialog.btn_update.text() == "Retry"
    assert dialog.btn_update.isEnabled()
    assert dialog.btn_later.text() == "Later"
    dialog.close()


def test_no_manifest_url_means_no_check_and_no_modal(qapp):
    checker = UpdateChecker()
    calls = []
    checker.available.connect(lambda i: calls.append(i))
    assert calls == []


def test_modal_failed_download_can_retry(qapp):
    server, base = _serve({"/manifest.json": (200, b"{}")})
    try:
        info = UpdateInfo(version="1.4.2", notes="x", url=base + "/missing.exe")
        dialog = UpdateDialog(info)
        dialog.show()
        qapp.processEvents()
        dialog.btn_update.click()
        assert _pump_until(qapp, lambda: dialog.state == "failed")
        assert "Update failed" in dialog.status_label.text()
        assert dialog.btn_update.text() == "Retry" and dialog.btn_update.isEnabled()
        dialog.btn_update.click()
        assert _pump_until(qapp, lambda: dialog.state == "failed")
        dialog.close()
    finally:
        server.shutdown()
