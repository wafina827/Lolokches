"""Control panel: status, recognised position, engine lines, move verdict."""
from __future__ import annotations

import chess
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

STYLE = """
QWidget { background: #14161b; color: #dfe3ea; font-family: 'Segoe UI'; font-size: 12px; }
QLabel#title { font-size: 15px; font-weight: 700; color: #ffffff; }
QLabel#status { color: #9aa4b6; }
QLabel#verdict { border-radius: 7px; padding: 8px 10px; font-size: 13px; font-weight: 700; }
QPushButton { background: #232833; border: 1px solid #333a49; border-radius: 6px; padding: 6px 10px; }
QPushButton:hover { background: #2c3340; }
QPushButton:pressed { background: #1c212a; }
QPushButton#primary { background: #2f9bff; color: #05121f; font-weight: 700; border: none; }
QPushButton#primary:hover { background: #55aeff; }
QComboBox, QLineEdit, QDoubleSpinBox {
    background: #1b1f27; border: 1px solid #2c3340; border-radius: 5px; padding: 3px 6px;
}
QTableWidget { background: #181b22; alternate-background-color: #1b1f27;
    border: 1px solid #242833; gridline-color: #242833; }
QTableWidget::item { padding: 2px 4px; }
QHeaderView::section { background: #1d2129; color: #9aa4b6; border: none; padding: 4px; }
QCheckBox { color: #c6cede; }
"""


class CoachPanel(QWidget):
    calibrate_requested = Signal()
    sync_requested = Signal()
    analyze_requested = Signal()
    pause_toggled = Signal(bool)
    overlay_toggled = Signal(bool)
    settings_changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Chess Screen Coach")
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(370)
        self._build()
        self.set_status("Not calibrated — click Calibrate over a board showing the start position.", "warn")

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("Chess Screen Coach")
        title.setObjectName("title")
        head.addWidget(title)
        head.addStretch(1)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._on_pause)
        head.addWidget(self.pause_btn)
        root.addLayout(head)

        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.verdict = QLabel("")
        self.verdict.setObjectName("verdict")
        self.verdict.setVisible(False)
        root.addWidget(self.verdict)

        body = QHBoxLayout()
        board_wrap = QVBoxLayout()
        self.board_view = QLabel()
        self.board_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.board_view.setTextFormat(Qt.TextFormat.RichText)
        board_wrap.addWidget(self.board_view)
        board_wrap.addStretch(1)
        body.addLayout(board_wrap)

        self.table = QTableWidget(4, 4)
        self.table.setHorizontalHeaderLabels(["#", "Move", "Eval", "Rating"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setColumnWidth(0, 24)
        self.table.setColumnWidth(1, 70)
        self.table.setColumnWidth(2, 62)
        self.table.setRowHeight(0, 24)
        for r in range(1, 4):
            self.table.setRowHeight(r, 24)
        body.addWidget(self.table, 1)
        root.addLayout(body)

        self.fen = QLineEdit()
        self.fen.setReadOnly(True)
        self.fen.setFont(QFont("Consolas", 8))
        self.fen.setToolTip("Recognised position (FEN)")
        root.addWidget(self.fen)

        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self.mode = QComboBox()
        self.mode.addItems(["Auto (you at bottom)", "I play White", "I play Black",
                            "Both sides (analysis)"])
        self.mode.currentIndexChanged.connect(self._emit_settings)
        grid.addWidget(QLabel("Side"), 0, 0)
        grid.addWidget(self.mode, 0, 1)

        self.arrows = QComboBox()
        self.arrows.addItems(["Best arrow only", "Best + top 3"])
        self.arrows.currentIndexChanged.connect(self._emit_settings)
        grid.addWidget(QLabel("Arrows"), 1, 0)
        grid.addWidget(self.arrows, 1, 1)

        self.think = QDoubleSpinBox()
        self.think.setRange(0.1, 5.0)
        self.think.setSingleStep(0.1)
        self.think.setValue(0.4)
        self.think.setSuffix(" s")
        self.think.valueChanged.connect(self._emit_settings)
        grid.addWidget(QLabel("Think time"), 2, 0)
        grid.addWidget(self.think, 2, 1)
        root.addLayout(grid)

        buttons = QHBoxLayout()
        self.calibrate_btn = QPushButton("Calibrate")
        self.calibrate_btn.setObjectName("primary")
        self.calibrate_btn.clicked.connect(self.calibrate_requested)
        buttons.addWidget(self.calibrate_btn)
        self.sync_btn = QPushButton("Sync from screen")
        self.sync_btn.clicked.connect(self.sync_requested)
        buttons.addWidget(self.sync_btn)
        self.analyse_btn = QPushButton("Analyse now")
        self.analyse_btn.clicked.connect(self.analyze_requested)
        buttons.addWidget(self.analyse_btn)
        root.addLayout(buttons)

        toggles = QHBoxLayout()
        self.overlay_chk = QCheckBox("Show arrows")
        self.overlay_chk.setChecked(True)
        self.overlay_chk.toggled.connect(self.overlay_toggled)
        toggles.addWidget(self.overlay_chk)
        self.hide_chk = QCheckBox("Hide overlay from capture")
        self.hide_chk.setChecked(True)
        self.hide_chk.setEnabled(False)
        toggles.addWidget(self.hide_chk)
        toggles.addStretch(1)
        root.addLayout(toggles)

        self.hotkey_hint = QLabel("Hotkeys: Ctrl+Alt+O show/hide arrows · Ctrl+Alt+B panel · Ctrl+Alt+P pause")
        self.hotkey_hint.setObjectName("status")
        self.hotkey_hint.setWordWrap(True)
        root.addWidget(self.hotkey_hint)

        self.set_board(chess.Board())

    # ---- panel API ------------------------------------------------------
    def set_status(self, message: str, kind: str = "info"):
        color = {"ok": "#51d66a", "warn": "#f2c94c", "error": "#eb5757"}.get(kind, "#9aa4b6")
        self.status.setText(message)
        self.status.setStyleSheet(f"color: {color};")

    def set_board(self, board: chess.Board):
        self.fen.setText(board.fen())
        self.board_view.setText(_board_html(board))

    def set_analysis(self, payload: dict):
        rows = payload.get("candidates") or []
        self.table.setRowCount(max(4, len(rows)))
        for r in range(self.table.rowCount()):
            for c in range(4):
                if self.table.item(r, c) is None:
                    self.table.setItem(r, c, QTableWidgetItem(""))
        for r, row in enumerate(rows):
            self.table.item(r, 0).setText(str(r + 1))
            self.table.item(r, 1).setText(row["san"])
            self.table.item(r, 2).setText(row["white_cp_text"])
            label_item = self.table.item(r, 3)
            label_item.setText(f"{row['tag']} {row['label']}" if row["tag"] in ("!!", "!") else row["label"])
            label_item.setForeground(QColor(row["color"]))
            for c in range(4):
                self.table.item(r, c).setToolTip(row.get("pv", ""))
        for r in range(len(rows), self.table.rowCount()):
            for c in range(4):
                self.table.item(r, c).setText("")
                self.table.item(r, c).setToolTip("")
        if payload.get("note"):
            self.set_status(payload["note"], "info")

    def set_verdict(self, verdict: dict):
        self.verdict.setVisible(True)
        text = f"{verdict['tag']}  {verdict['label']}  ·  {verdict['detail']}  ·  {verdict['why']}"
        self.verdict.setText(text)
        color = QColor(verdict["color"])
        fg = "#06121c" if color.lightness() > 150 else "#ffffff"
        self.verdict.setStyleSheet(
            f"background: {verdict['color']}; color: {fg}; border-radius: 7px;"
            f" padding: 8px 10px; font-weight: 700;")

    def set_paused(self, paused: bool):
        self.pause_btn.blockSignals(True)
        self.pause_btn.setChecked(paused)
        self.pause_btn.setText("Resume" if paused else "Pause")
        self.pause_btn.blockSignals(False)

    def set_capture_exclusion(self, supported: bool):
        self.hide_chk.setEnabled(supported)
        self.hide_chk.setChecked(supported)
        if not supported:
            self.hide_chk.setToolTip("Not supported on this Windows build — the overlay will blink during capture instead.")

    # ---- internals ------------------------------------------------------
    def _on_pause(self, checked: bool):
        self.pause_btn.setText("Resume" if checked else "Pause")
        self.pause_toggled.emit(checked)

    def _emit_settings(self, *_):
        self.settings_changed.emit({
            "mode": ["auto", "white", "black", "both"][self.mode.currentIndex()],
            "arrows": "best" if self.arrows.currentIndex() == 0 else "top3",
            "think_time": float(self.think.value()),
        })


def _board_html(board: chess.Board) -> str:
    glyphs = {chess.PAWN: "♙", chess.KNIGHT: "♘", chess.BISHOP: "♗",
              chess.ROOK: "♖", chess.QUEEN: "♕", chess.KING: "♔"}
    cells = []
    for rank in range(7, -1, -1):
        row = []
        for file in range(8):
            sq = chess.square(file, rank)
            piece = board.piece_at(sq)
            bg = "#e9d5b0" if (rank + file) % 2 else "#a97e52"
            symbol = glyphs[piece.piece_type] if piece else "&nbsp;"
            fg = "#f4f4f4" if piece and piece.color == chess.WHITE else "#111111"
            shadow = "text-shadow: 0 0 1px #000;" if piece and piece.color == chess.WHITE else ""
            row.append(f'<td bgcolor="{bg}" style="{shadow}"><font color="{fg}">{symbol}</font></td>')
        cells.append("<tr>" + "".join(row) + "</tr>")
    return ('<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
            ' font-family:Segoe UI Symbol; font-size:18px;">' + "".join(cells) + "</table>")
