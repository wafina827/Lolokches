"""In-app update check, download and modal.

The app reads a small JSON manifest describing the latest release::

    {
      "version": "1.4.2",
      "notes": "Faster board sync, improved engine arrows, and bug fixes.",
      "url": "https://example.com/ChessScreenCoach.exe",
      "sha256": "<optional checksum of the exe>",
      "whats_new": "https://example.com/changelog"
    }

Where the manifest lives is configured by the ``CSC_UPDATE_URL`` environment
variable or the ``--update-url`` command line flag. When no manifest URL is
configured the app skips the check silently and never shows the update modal.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import urllib.request
from dataclasses import dataclass
from urllib.parse import urljoin

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel,
                               QProgressBar, QPushButton, QVBoxLayout)

from .icons import svg_pixmap

USER_AGENT = "ChessScreenCoach"


@dataclass
class UpdateInfo:
    version: str
    notes: str = ""
    url: str = ""
    sha256: str = ""
    whats_new_url: str = ""


def parse_version(value: str) -> tuple:
    numbers = [int(part) for part in re.findall(r"\d+", str(value))[:4]]
    return tuple((numbers + [0, 0, 0, 0])[:4])


def is_newer(remote: str, current: str) -> bool:
    """True when ``remote`` is a strictly newer version than ``current``."""
    return parse_version(remote) > parse_version(current)


def parse_manifest(data, base_url: str = "") -> UpdateInfo:
    if not isinstance(data, dict):
        raise ValueError("update manifest is not a JSON object")
    version = str(data.get("version") or "").strip()
    if not version:
        raise ValueError("update manifest has no version")
    notes = str(data.get("notes") or data.get("summary") or "").strip()
    url = str(data.get("url") or data.get("download_url") or "").strip()
    whats_new = str(data.get("whats_new") or data.get("whats_new_url")
                    or data.get("changelog") or "").strip()
    if base_url:
        if url:
            url = urljoin(base_url, url)
        if whats_new:
            whats_new = urljoin(base_url, whats_new)
    return UpdateInfo(version=version, notes=notes, url=url,
                      sha256=str(data.get("sha256") or "").strip(),
                      whats_new_url=whats_new)


def fetch_manifest(url: str, timeout: float = 8.0) -> UpdateInfo:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read(256 * 1024)
    data = json.loads(payload.decode("utf-8"))
    return parse_manifest(data, base_url=url)


class UpdateChecker(QObject):
    """Checks a manifest in a daemon thread and reports the result by signal."""

    available = Signal(object)      # UpdateInfo
    up_to_date = Signal()
    failed = Signal(str)

    def check(self, manifest_url: str, current_version: str, fetcher=None):
        thread = threading.Thread(
            target=self._run, args=(manifest_url, current_version, fetcher),
            name="update-check", daemon=True)
        thread.start()

    def _run(self, manifest_url, current_version, fetcher):
        try:
            info = fetcher(manifest_url) if fetcher is not None else fetch_manifest(manifest_url)
        except Exception as exc:  # network, JSON, manifest errors
            self.failed.emit(str(exc))
            return
        if is_newer(info.version, current_version):
            self.available.emit(info)
        else:
            self.up_to_date.emit()


UPDATE_STYLE = """
QDialog { background: transparent; }
QFrame#updateCard { background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 16px; }
QLabel { background: transparent; color: #111318; font-family: 'Segoe UI'; }
QLabel#updateTitle { font-size: 17px; font-weight: 700; color: #111318; }
QLabel#versionPill {
    background: #F3F4F6; border-radius: 9px; padding: 2px 8px;
    color: #6B7280; font-size: 11px; font-weight: 600;
}
QLabel#updateNotes { color: #4B5563; font-size: 12px; }
QLabel#updateStatus { font-size: 11px; color: #6B7280; }
QPushButton#closeBtn {
    background: transparent; border: none; color: #6B7280; font-size: 15px;
    padding: 0px; border-radius: 13px;
}
QPushButton#closeBtn:hover { background: #F3F4F6; color: #111318; }
QPushButton#linkBtn {
    background: transparent; border: none; color: #6B7280; font-size: 12px;
    text-decoration: underline; padding: 2px;
}
QPushButton#linkBtn:hover { color: #111318; }
QPushButton#updateSecondary {
    background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 9px;
    color: #111318; font-weight: 600; padding: 8px;
}
QPushButton#updateSecondary:hover { background: #F9FAFB; border-color: #D1D5DB; }
QPushButton#updatePrimary {
    background: #111318; border: 1px solid #111318; border-radius: 9px;
    color: #FFFFFF; font-weight: 600; padding: 8px;
}
QPushButton#updatePrimary:hover { background: #1F232B; border-color: #1F232B; }
QPushButton#updatePrimary:disabled { background: #6B7280; border-color: #6B7280; }
QProgressBar {
    background: #E5E7EB; border: none; border-radius: 2px;
    min-height: 4px; max-height: 4px; text-align: center;
}
QProgressBar::chunk { background: #111318; border-radius: 2px; }
"""


class UpdateDialog(QDialog):
    """Modal card that dims the panel and offers Later / Update now.

    ``installer(info, downloaded_path)`` is called once the download finished;
    raising an exception turns the modal into the failed state with Retry.
    """

    _progress = Signal(int)
    _downloaded = Signal(str)
    _download_failed = Signal(str)

    def __init__(self, info: UpdateInfo, installer=None, parent=None,
                 prompt_delay_ms: int = 450):
        super().__init__(parent)
        self.info = info
        self.installer = installer
        self._prompt_delay_ms = prompt_delay_ms
        self.state = "idle"
        self.download_path = ""
        self._thread: threading.Thread | None = None

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setObjectName("updateDialog")
        self.setStyleSheet(UPDATE_STYLE)
        self._build()
        self._progress.connect(self._on_progress)
        self._downloaded.connect(self._on_downloaded)
        self._download_failed.connect(self._on_download_failed)

    # ---- construction ---------------------------------------------------
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.card = QFrame()
        self.card.setObjectName("updateCard")
        self.card.setFixedWidth(340)
        row.addWidget(self.card)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 14, 24, 24)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.addStretch(1)
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("closeBtn")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Close")
        self.btn_close.clicked.connect(self.reject)
        top.addWidget(self.btn_close)
        lay.addLayout(top)

        logo = QLabel()
        logo.setPixmap(svg_pixmap("logo-update-knight.svg", 48, 48))
        logo.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(logo)
        lay.addSpacing(4)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_row.addStretch(1)
        self.title_label = QLabel("Update available")
        self.title_label.setObjectName("updateTitle")
        title_row.addWidget(self.title_label)
        self.version_label = QLabel(f"v{self.info.version}")
        self.version_label.setObjectName("versionPill")
        title_row.addWidget(self.version_label)
        title_row.addStretch(1)
        lay.addLayout(title_row)

        self.notes_label = QLabel(self.info.notes or "A new version is available.")
        self.notes_label.setObjectName("updateNotes")
        self.notes_label.setWordWrap(True)
        self.notes_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.notes_label)

        self.link_btn = QPushButton("What's new ↗")
        self.link_btn.setObjectName("linkBtn")
        self.link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link_btn.setToolTip("Open the release notes")
        self.link_btn.clicked.connect(self._open_whats_new)
        link_row = QHBoxLayout()
        link_row.addStretch(1)
        link_row.addWidget(self.link_btn)
        link_row.addStretch(1)
        lay.addLayout(link_row)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        self.status_label = QLabel("")
        self.status_label.setObjectName("updateStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.status_label.setVisible(False)
        lay.addWidget(self.status_label)
        lay.addSpacing(4)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.btn_later = QPushButton("Later")
        self.btn_later.setObjectName("updateSecondary")
        self.btn_later.setMinimumHeight(38)
        self.btn_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_later.clicked.connect(self.reject)
        buttons.addWidget(self.btn_later, 1)
        self.btn_update = QPushButton("Update now")
        self.btn_update.setObjectName("updatePrimary")
        self.btn_update.setMinimumHeight(38)
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.clicked.connect(self._on_update_clicked)
        buttons.addWidget(self.btn_update, 1)
        lay.addLayout(buttons)

    # ---- placement / painting ------------------------------------------
    def _fit_to_parent(self):
        parent = self.parentWidget()
        if parent is None:
            return
        top_left = parent.mapToGlobal(QPoint(0, 0))
        self.setGeometry(QRect(top_left, parent.size()))

    def showEvent(self, event):
        self._fit_to_parent()
        super().showEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(17, 19, 24, 90))

    # ---- actions --------------------------------------------------------
    def _open_whats_new(self):
        url = self.info.whats_new_url or self.info.url
        if url:
            QDesktopServices.openUrl(QUrl(url))
            return
        self._show_status("No release notes link is configured for this update.", "#6B7280")

    def _show_status(self, text: str, color: str = "#6B7280"):
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color}; font-size: 11px;")
        self.status_label.setVisible(True)

    def _set_state(self, state: str):
        self.state = state

    def _on_update_clicked(self):
        if self.state in ("downloading", "installing", "done"):
            return
        self.btn_later.setText("Later")
        if not (self.info.url or "").strip():
            self._fail("Update failed: no download URL is configured for this update.")
            return
        self._set_state("downloading")
        self._show_status("Downloading...")
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.btn_update.setEnabled(False)
        self._start_download()

    def _start_download(self):
        self.download_path = os.path.join(tempfile.gettempdir(),
                                          f"ChessScreenCoach-update-{id(self)}.exe")

        def worker():
            try:
                request = urllib.request.Request(self.info.url, headers={"User-Agent": USER_AGENT})
                digest = hashlib.sha256()
                received = 0
                with urllib.request.urlopen(request, timeout=30) as response, \
                        open(self.download_path, "wb") as handle:
                    total = int(response.headers.get("Content-Length") or 0)
                    while True:
                        chunk = response.read(65536)
                        if not chunk:
                            break
                        handle.write(chunk)
                        digest.update(chunk)
                        received += len(chunk)
                        if total:
                            self._progress.emit(min(100, int(received * 100 / total)))
                if self.info.sha256 and digest.hexdigest().lower() != self.info.sha256.lower():
                    raise ValueError("the downloaded file did not match its checksum")
                self._downloaded.emit(self.download_path)
            except Exception as exc:
                self._download_failed.emit(str(exc))

        self._thread = threading.Thread(target=worker, name="update-download", daemon=True)
        self._thread.start()

    def _on_progress(self, percent: int):
        if self.state != "downloading":
            return
        self.progress.setRange(0, 100)
        self.progress.setValue(percent)
        self._show_status(f"Downloading... {percent}%")

    def _on_downloaded(self, path: str):
        if self.state != "downloading":
            return
        self._set_state("installing")
        self.progress.setVisible(False)
        self._show_status("Installing...")
        if self.installer is None:
            self._fail("Update failed: in-app install is not available in this build.")
            return
        try:
            self.installer(self.info, path)
        except Exception as exc:
            self._fail(f"Update failed: {exc}")
            return
        self._set_state("done")
        self._show_status("Installed. Restart the app to use the new version.", "#16A34A")
        self.btn_update.setEnabled(False)
        QTimer.singleShot(1400, self.accept)

    def _on_download_failed(self, message: str):
        if self.state != "downloading":
            return
        self._fail(f"Update failed: {message}")

    def _fail(self, message: str):
        if self.state in ("done", "failed"):
            return
        self._set_state("failed")
        self.progress.setVisible(False)
        self._show_status(message, "#DC2626")
        self.btn_update.setText("Retry")
        self.btn_update.setEnabled(True)
        self.btn_later.setText("Later")
