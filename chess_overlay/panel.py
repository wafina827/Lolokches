"""Control panel: status, recognised position, engine lines, move verdict.

The look is a compact dark dashboard: icon rail on the left, rounded cards,
purple accent. Everything the coach needs is a card, and the recognised
chessboard can be shown or hidden with one toggle.
"""
from __future__ import annotations

import math

import chess
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter,
                           QPen)
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .engine import verdict_title
from .openings import OPENINGS

ACCENT = "#8b5cf6"
ACCENT_LIGHT = "#b79cff"
MUTED = "#7c85a0"

STYLE = """
QWidget#root { background: #0b0e18; color: #e7e9f3; font-family: 'Segoe UI'; font-size: 12px; }
QWidget#rail { background: #080a12; border-right: 1px solid #171b2a; }

QLabel { background: transparent; color: #dfe3f2; }
QLabel#title { font-size: 17px; font-weight: 700; color: #ffffff; }
QLabel#subtitle { color: #6f7893; font-size: 11px; }
QLabel#sectionLabel { color: #6b7490; font-size: 10px; font-weight: 700; }
QLabel#status { color: #aab2c8; font-size: 12px; }
QLabel#muted { color: #78819b; font-size: 11px; }
QLabel#big { color: #ffffff; font-size: 20px; font-weight: 700; }
QLabel#logo {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #9d74ff, stop:1 #6d28d9);
    border-radius: 12px; color: #ffffff; font-size: 20px;
}
QLabel#pill {
    background: #141a2b; border: 1px solid #232c45; border-radius: 10px;
    padding: 3px 10px; color: #9aa4c0; font-size: 10px; font-weight: 700;
}

QFrame#card { background: #121625; border: 1px solid #1d2234; border-radius: 14px; }

QPushButton {
    background: #1a1f30; border: 1px solid #262d44; border-radius: 9px;
    padding: 7px 12px; color: #dfe3f2;
}
QPushButton:hover { background: #232a40; border-color: #38405f; }
QPushButton:pressed { background: #151a29; }
QPushButton:checked { background: #241b40; border-color: #45327a; color: #c9b6ff; }
QPushButton#primary { background: #8b5cf6; border: none; color: #ffffff; font-weight: 700; }
QPushButton#primary:hover { background: #9d74ff; }
QPushButton#primary:pressed { background: #7c3aed; }
QPushButton#railBtn {
    background: transparent; border: none; border-radius: 10px;
    color: #7f89a6; font-size: 16px; padding: 0px;
}
QPushButton#railBtn:hover { background: #161b2b; color: #c9d0e6; }
QPushButton#railBtn:checked { background: #241b40; color: #b79cff; }

QComboBox, QLineEdit, QDoubleSpinBox {
    background: #0e1220; border: 1px solid #232a40; border-radius: 8px;
    padding: 4px 8px; color: #dfe3f2; selection-background-color: #8b5cf6;
}
QComboBox:hover, QLineEdit:hover, QDoubleSpinBox:hover { border-color: #38405f; }
QComboBox QAbstractItemView {
    background: #121625; border: 1px solid #262d44; color: #dfe3f2;
    selection-background-color: #2a2150;
}
QLineEdit#fen { font-family: 'Consolas'; font-size: 10px; color: #8f99b5; padding: 5px 8px; }

QCheckBox { color: #aab2c8; spacing: 6px; }
QCheckBox::indicator {
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid #333c58; background: #0e1220;
}
QCheckBox::indicator:checked { background: #8b5cf6; border-color: #8b5cf6; }

QTableWidget {
    background: transparent; border: none; gridline-color: transparent;
    selection-background-color: #241b40;
}
QTableWidget::item { padding: 3px 4px; }
QHeaderView::section {
    background: transparent; color: #6b7490; border: none;
    padding: 3px 4px; font-size: 10px; font-weight: 700;
}
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #2a3149; border-radius: 4px; min-height: 20px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
"""


class EvalBar(QWidget):
    """Thin evaluation gauge: the purple fill grows with White's advantage."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(6)
        self.setToolTip("Evaluation: the purple bar shows White's advantage")
        self._fraction = 0.5

    @staticmethod
    def fraction(cp) -> float:
        if cp is None:
            return 0.5
        if cp >= 9000:
            return 1.0
        if cp <= -9000:
            return 0.0
        return 0.5 + 0.5 * math.tanh(cp / 400.0)

    def set_cp(self, cp):
        self._fraction = self.fraction(cp)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0, 0, self.width(), self.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1b2134"))
        painter.drawRoundedRect(rect, 3, 3)

        width = self._fraction * rect.width()
        if width > 1:
            gradient = QLinearGradient(0, 0, rect.width(), 0)
            gradient.setColorAt(0.0, QColor("#6d28d9"))
            gradient.setColorAt(0.6, QColor("#8b5cf6"))
            gradient.setColorAt(1.0, QColor("#a78bfa"))
            painter.setBrush(QBrush(gradient))
            painter.drawRoundedRect(QRectF(0, 0, width, rect.height()), 3, 3)

        painter.setPen(QPen(QColor("#3a4360"), 1))
        mid = rect.width() / 2
        painter.drawLine(QPointF(mid, 0), QPointF(mid, rect.height()))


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
        self.setObjectName("root")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(520)
        self.resize(540, 690)
        self._board_flipped = False
        self._build()
        self.set_status("Not calibrated — click Calibrate over a board showing the start position.", "warn")

    # ---- construction ---------------------------------------------------
    def _build(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_rail())

        content = QVBoxLayout()
        content.setContentsMargins(16, 14, 16, 12)
        content.setSpacing(10)
        root.addLayout(content, 1)

        content.addLayout(self._build_header())
        content.addWidget(self._build_status_card())
        content.addWidget(self._build_verdict_card())
        content.addLayout(self._build_middle())
        content.addWidget(self._build_settings_card())
        content.addLayout(self._build_actions())
        content.addWidget(self._build_fen())
        content.addWidget(self._build_hotkeys())

        self.set_board(chess.Board())

    # -- rail
    def _rail_button(self, glyph: str, tip: str) -> QPushButton:
        btn = QPushButton(glyph)
        btn.setObjectName("railBtn")
        btn.setFixedSize(38, 38)
        btn.setToolTip(tip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _build_rail(self) -> QWidget:
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(56)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(9, 14, 9, 14)
        lay.setSpacing(8)

        logo = QLabel("♞")
        logo.setObjectName("logo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(38, 38)
        logo.setToolTip("Chess Screen Coach")
        lay.addWidget(logo, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(10)

        self.rail_board = self._rail_button("♟", "Show or hide the chessboard")
        self.rail_board.setCheckable(True)
        self.rail_board.setChecked(True)
        self.rail_board.toggled.connect(self.set_board_visible)
        lay.addWidget(self.rail_board, 0, Qt.AlignmentFlag.AlignHCenter)

        self.rail_calibrate = self._rail_button(
            "◎", "Calibrate: drag a box around a board showing the start position")
        self.rail_calibrate.clicked.connect(self.calibrate_requested)
        lay.addWidget(self.rail_calibrate, 0, Qt.AlignmentFlag.AlignHCenter)

        self.rail_sync = self._rail_button("↻", "Sync the position from the screen")
        self.rail_sync.clicked.connect(self.sync_requested)
        lay.addWidget(self.rail_sync, 0, Qt.AlignmentFlag.AlignHCenter)

        self.rail_analyse = self._rail_button("◔", "Analyse the current position now")
        self.rail_analyse.clicked.connect(self.analyze_requested)
        lay.addWidget(self.rail_analyse, 0, Qt.AlignmentFlag.AlignHCenter)

        lay.addStretch(1)
        pause = self._rail_button("❚❚", "Pause / resume the coach")
        pause.clicked.connect(
            lambda: self.pause_btn.setChecked(not self.pause_btn.isChecked()))
        lay.addWidget(pause, 0, Qt.AlignmentFlag.AlignHCenter)
        return rail

    # -- header
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        titles = QVBoxLayout()
        titles.setSpacing(1)
        title = QLabel("Chess Screen Coach")
        title.setObjectName("title")
        subtitle = QLabel("Screen-reading coach · arrows over any chess board")
        subtitle.setObjectName("subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        row.addLayout(titles)
        row.addStretch(1)

        self.capture_pill = QLabel("Capture-safe")
        self.capture_pill.setObjectName("pill")
        self.capture_pill.setToolTip("Arrows are hidden from screen capture.")
        row.addWidget(self.capture_pill)

        self.board_btn = QPushButton("Board")
        self.board_btn.setCheckable(True)
        self.board_btn.setChecked(True)
        self.board_btn.setToolTip("Show or hide the recognised chessboard")
        self.board_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.board_btn.toggled.connect(self.set_board_visible)
        row.addWidget(self.board_btn)

        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_btn.toggled.connect(self._on_pause)
        row.addWidget(self.pause_btn)
        return row

    # -- cards
    def _card(self, margins=(12, 10, 12, 10), spacing=6) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(*margins)
        lay.setSpacing(spacing)
        return card

    def _section(self, text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("sectionLabel")
        return label

    def _build_status_card(self) -> QFrame:
        card = self._card()
        card.layout().addWidget(self._section("Status"))
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        card.layout().addWidget(self.status)
        return card

    def _build_verdict_card(self) -> QFrame:
        self.verdict_card = self._card()
        self.verdict_card.layout().addWidget(self._section("Last move"))
        self.verdict = QLabel("")
        self.verdict.setObjectName("verdict")
        self.verdict.setWordWrap(True)
        self.verdict_card.layout().addWidget(self.verdict)
        self.verdict_card.setVisible(False)
        return self.verdict_card

    def _build_middle(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._build_board_card())
        row.addWidget(self._build_lines_card(), 1)
        return row

    def _build_board_card(self) -> QFrame:
        self.board_card = self._card(margins=(10, 10, 10, 10), spacing=4)
        self.board_card.setFixedWidth(208)

        head = QHBoxLayout()
        head.setSpacing(4)
        head.addWidget(self._section("Position"))
        head.addStretch(1)
        self.turn_lbl = QLabel("White to move")
        self.turn_lbl.setObjectName("muted")
        head.addWidget(self.turn_lbl)
        self.board_card.layout().addLayout(head)

        self.board_view = QLabel()
        self.board_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.board_view.setTextFormat(Qt.TextFormat.RichText)
        self.board_card.layout().addWidget(self.board_view, 1,
                                           Qt.AlignmentFlag.AlignCenter)
        return self.board_card

    def _build_lines_card(self) -> QFrame:
        card = self._card(margins=(12, 10, 12, 10), spacing=4)

        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self._section("Engine lines"))
        head.addStretch(1)
        self.best_move = QLabel("—")
        self.best_move.setObjectName("big")
        head.addWidget(self.best_move)
        self.best_eval = QLabel("")
        self.best_eval.setObjectName("muted")
        head.addWidget(self.best_eval)
        card.layout().addLayout(head)

        self.eval_bar = EvalBar()
        card.layout().addWidget(self.eval_bar)

        self.table = QTableWidget(4, 4)
        self.table.setHorizontalHeaderLabels(["#", "Move", "Eval", "Rating"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setColumnWidth(0, 20)
        self.table.setColumnWidth(1, 50)
        self.table.setColumnWidth(2, 52)
        for r in range(4):
            self.table.setRowHeight(r, 24)
        self.table.horizontalHeader().setFixedHeight(22)
        card.layout().addWidget(self.table, 1)
        return card

    def _build_settings_card(self) -> QFrame:
        card = self._card(margins=(12, 10, 12, 10), spacing=6)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(3)

        self.mode = QComboBox()
        self.mode.addItems(["Auto", "I play White", "I play Black", "Both sides"])
        self.mode.setToolTip("Who you are. Auto follows the side at the bottom "
                             "of the calibrated board.")
        self.mode.currentIndexChanged.connect(self._emit_settings)

        self.arrows = QComboBox()
        self.arrows.addItems(["Best only", "Best + top 3"])
        self.arrows.currentIndexChanged.connect(self._emit_settings)

        self.think = QDoubleSpinBox()
        self.think.setRange(0.1, 5.0)
        self.think.setSingleStep(0.1)
        self.think.setValue(0.4)
        self.think.setSuffix(" s")
        self.think.valueChanged.connect(self._emit_settings)

        for col, (text, widget) in enumerate((("Side", self.mode),
                                              ("Arrows", self.arrows),
                                              ("Think time", self.think))):
            label = QLabel(text)
            label.setObjectName("muted")
            grid.addWidget(label, 0, col)
            grid.addWidget(widget, 1, col)
            grid.setColumnStretch(col, 1)

        self.overlay_chk = QCheckBox("Show arrows")
        self.overlay_chk.setChecked(True)
        self.overlay_chk.setToolTip("Draw the suggested moves over the board")
        self.overlay_chk.toggled.connect(self.overlay_toggled)
        grid.addWidget(self.overlay_chk, 2, 0)

        self.hide_chk = QCheckBox("Hide from capture")
        self.hide_chk.setChecked(True)
        self.hide_chk.setEnabled(False)
        self.hide_chk.setToolTip(
            "Hide the arrows from screen capture so the coach does not read them "
            "as board content.")
        grid.addWidget(self.hide_chk, 2, 1, 1, 2)

        self.opening = QComboBox()
        self.opening.addItem("Engine only")
        self._opening_items = [("Engine only", None)]
        for o in OPENINGS:
            self.opening.addItem(o.name)
            self._opening_items.append((o.name, o.name_id))
        self.opening.currentIndexChanged.connect(self._emit_settings)

        opening_lbl = QLabel("Pembukaan / Opening")
        opening_lbl.setObjectName("muted")
        grid.addWidget(opening_lbl, 3, 0)
        grid.addWidget(self.opening, 3, 1, 1, 2)
        card.layout().addLayout(grid)

        self.opening_status = QLabel("Opening: Engine only")
        self.opening_status.setObjectName("muted")
        card.layout().addWidget(self.opening_status)
        return card

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        self.calibrate_btn = QPushButton("Calibrate")
        self.calibrate_btn.setObjectName("primary")
        self.calibrate_btn.setMinimumHeight(32)
        self.calibrate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.calibrate_btn.clicked.connect(self.calibrate_requested)
        row.addWidget(self.calibrate_btn, 1)

        self.sync_btn = QPushButton("Sync from screen")
        self.sync_btn.setMinimumHeight(32)
        self.sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_btn.clicked.connect(self.sync_requested)
        row.addWidget(self.sync_btn, 1)

        self.analyse_btn = QPushButton("Analyse now")
        self.analyse_btn.setMinimumHeight(32)
        self.analyse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analyse_btn.clicked.connect(self.analyze_requested)
        row.addWidget(self.analyse_btn, 1)
        return row

    def _build_fen(self) -> QLineEdit:
        self.fen = QLineEdit()
        self.fen.setObjectName("fen")
        self.fen.setReadOnly(True)
        self.fen.setFont(QFont("Consolas", 8))
        self.fen.setToolTip("Recognised position (FEN)")
        return self.fen

    def _build_hotkeys(self) -> QLabel:
        self.hotkey_hint = QLabel(
            "Hotkeys: Ctrl+Alt+O show/hide arrows · Ctrl+Alt+B panel · Ctrl+Alt+P pause")
        self.hotkey_hint.setObjectName("muted")
        self.hotkey_hint.setWordWrap(True)
        return self.hotkey_hint

    # ---- panel API ------------------------------------------------------
    def set_status(self, message: str, kind: str = "info"):
        color = {"ok": "#4ade80", "warn": "#fbbf24", "error": "#f87171"}.get(kind, "#9aa4b6")
        self.status.setText(message)
        self.status.setStyleSheet(f"color: {color};")

    def set_board(self, board: chess.Board, flipped: bool = False):
        """Show the recognised position, bottom side first like the site."""
        self._board_flipped = flipped
        self.fen.setText(board.fen())
        self.board_view.setText(_board_html(board, flipped))
        self.turn_lbl.setText(
            "Black to move" if board.turn == chess.BLACK else "White to move")
        self.board_view.setToolTip(board.fen())

    def set_board_visible(self, visible: bool):
        """Toggle the mini-board card (and keep both toggle buttons in step)."""
        self.board_card.setVisible(visible)
        for btn in (self.board_btn, self.rail_board):
            if btn.isChecked() != visible:
                btn.blockSignals(True)
                btn.setChecked(visible)
                btn.blockSignals(False)
        self.updateGeometry()

    def set_analysis(self, payload: dict):
        rows = payload.get("candidates") or []
        if rows:
            self.best_move.setText(rows[0]["san"])
            self.best_eval.setText(rows[0]["white_cp_text"])
            self.best_eval.setStyleSheet(f"color: {rows[0]['color']}; font-weight: 600;")
            cp = rows[0]["cp"]
            if payload.get("turn") == "Black":
                cp = -cp
            self.eval_bar.set_cp(cp)
        else:
            self.best_move.setText("—")
            self.best_eval.setText("")
            self.best_eval.setStyleSheet("")
            self.eval_bar.set_cp(None)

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

        opening = payload.get("opening") or {}
        name = opening.get("name")
        in_book = opening.get("in_book", False)
        if name:
            self.opening_status.setText(
                f"Opening: {name} — in book" if in_book else f"Opening: {name}")
        else:
            self.opening_status.setText("Opening: Engine only")

    def set_verdict(self, verdict: dict):
        self.verdict_card.setVisible(True)
        text = (f"{verdict_title(verdict['label'], verdict['tag'])}  ·  "
                f"{verdict['detail']}  ·  {verdict['why']}")
        self.verdict.setText(text)
        color = QColor(verdict["color"])
        fg = "#0b0e18" if color.lightness() > 150 else "#ffffff"
        self.verdict.setStyleSheet(
            f"background: {verdict['color']}; color: {fg}; border-radius: 9px;"
            f" padding: 8px 10px; font-weight: 700;")

    def set_paused(self, paused: bool):
        self.pause_btn.blockSignals(True)
        self.pause_btn.setChecked(paused)
        self.pause_btn.setText("Resume" if paused else "Pause")
        self.pause_btn.blockSignals(False)

    def set_capture_exclusion(self, supported: bool):
        self.hide_chk.setEnabled(supported)
        self.hide_chk.setChecked(supported)
        if supported:
            self.capture_pill.setText("Capture-safe")
            self.capture_pill.setStyleSheet("")
            self.capture_pill.setToolTip("Arrows are hidden from screen capture.")
            self.hide_chk.setToolTip(
                "Hide the arrows from screen capture so the coach does not read "
                "them as board content.")
        else:
            self.capture_pill.setText("Visible to capture")
            self.capture_pill.setStyleSheet(
                "background: #2a1e14; border: 1px solid #4a3418;"
                " border-radius: 10px; padding: 3px 10px; color: #fbbf24;"
                " font-size: 10px; font-weight: 700;")
            self.capture_pill.setToolTip(
                "Not supported on this Windows build — the overlay will blink "
                "during capture instead.")
            self.hide_chk.setToolTip(
                "Not supported on this Windows build — the overlay will blink "
                "during capture instead.")

    # ---- internals ------------------------------------------------------
    def _on_pause(self, checked: bool):
        self.pause_btn.setText("Resume" if checked else "Pause")
        self.pause_toggled.emit(checked)

    def _emit_settings(self, *_):
        idx = self.opening.currentIndex()
        opening = self._opening_items[idx][1] if idx < len(self._opening_items) else None
        self.settings_changed.emit({
            "mode": ["auto", "white", "black", "both"][self.mode.currentIndex()],
            "arrows": "best" if self.arrows.currentIndex() == 0 else "top3",
            "think_time": float(self.think.value()),
            "opening": opening,
        })


def _board_html(board: chess.Board, flipped: bool = False) -> str:
    glyphs = {chess.PAWN: "♙", chess.KNIGHT: "♘", chess.BISHOP: "♗",
              chess.ROOK: "♖", chess.QUEEN: "♕", chess.KING: "♔"}
    rows = []
    for row in range(8):
        cells = []
        for col in range(8):
            # "flipped" mirrors the board so the player's own side is at the bottom.
            rank, file = (row, 7 - col) if flipped else (7 - row, col)
            piece = board.piece_at(chess.square(file, rank))
            bg = "#e8d6b4" if (rank + file) % 2 else "#a87c50"
            symbol = glyphs[piece.piece_type] if piece else "&nbsp;"
            fg = "#f7f7f7" if piece and piece.color == chess.WHITE else "#141414"
            shadow = "text-shadow: 0 0 1px #000;" if piece and piece.color == chess.WHITE else ""
            cells.append(f'<td width="23" height="23" align="center" valign="middle"'
                         f' bgcolor="{bg}" style="{shadow}">'
                         f'<font color="{fg}">{symbol}</font></td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return ('<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
            ' font-family:Segoe UI Symbol; font-size:18px;">' + "".join(rows) + "</table>")
