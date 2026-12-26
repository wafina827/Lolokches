"""Control panel: status, recognised position, engine lines, move verdict.

The look is a light monochrome dashboard: soft grey window, white rounded
cards, black accent. The header carries the brand, the capture indicator and
the Board / Pause buttons. Everything the coach needs is a card, and the
recognised chessboard can be shown (expanded) or hidden (compact).
"""
from __future__ import annotations

import math

import chess
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QPainter, QPainterPath, QPen,
                           QPolygonF)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox,
                               QDoubleSpinBox, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QStyledItemDelegate,
                               QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from .engine import verdict_title
from .icons import svg_icon, svg_pixmap
from .openings import OPENINGS

BG = "#F5F6F8"
CARD = "#FFFFFF"
BORDER = "#E5E7EB"
TEXT = "#111318"
MUTED = "#6B7280"
FIELD_BORDER = "#D1D5DB"

STYLE = f"""
QWidget#root {{ background: {BG}; color: {TEXT}; font-family: 'Segoe UI'; font-size: 12px; }}
QLabel {{ background: transparent; color: {TEXT}; border: none; }}
QLabel#title {{ font-size: 18px; font-weight: 700; color: {TEXT}; }}
QLabel#subtitle {{ color: {MUTED}; font-size: 11px; }}
QLabel#sectionTitle {{ font-size: 15px; font-weight: 600; color: {TEXT}; }}
QLabel#status {{ color: #374151; font-size: 12px; }}
QLabel#muted {{ color: {MUTED}; font-size: 11px; }}
QLabel#big {{ color: {TEXT}; font-size: 20px; font-weight: 700; }}
QLabel#pill {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px;
    padding: 4px 11px; color: {TEXT}; font-size: 11px; font-weight: 600;
}}
QLabel#evalPill {{
    background: #F3F4F6; border: none; border-radius: 10px;
    padding: 2px 9px; color: {TEXT}; font-family: 'Consolas'; font-size: 12px;
    font-weight: 600;
}}

QFrame#banner {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#footer {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; }}

QPushButton {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 9px;
    padding: 7px 13px; color: {TEXT}; font-weight: 600;
}}
QPushButton:hover {{ background: #F9FAFB; border-color: {FIELD_BORDER}; }}
QPushButton:pressed {{ background: #F3F4F6; }}
QPushButton:checked {{ background: #F3F4F6; border-color: {FIELD_BORDER}; }}
QPushButton:disabled {{ color: #9CA3AF; background: #F9FAFB; }}
QPushButton#primary {{ background: {TEXT}; border: 1px solid {TEXT}; color: #FFFFFF; }}
QPushButton#primary:hover {{ background: #1F232B; border-color: #1F232B; }}
QPushButton#primary:pressed {{ background: #000000; border-color: #000000; }}
QPushButton#iconBtn {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px; padding: 4px; }}
QPushButton#iconBtn:hover {{ background: #F9FAFB; border-color: {FIELD_BORDER}; }}

QComboBox, QDoubleSpinBox {{
    background: {CARD}; border: 1px solid {FIELD_BORDER}; border-radius: 8px;
    padding: 5px 10px; color: {TEXT}; min-height: 22px;
    selection-background-color: #F3F4F6; selection-color: {TEXT};
}}
QComboBox:hover, QDoubleSpinBox:hover {{ border-color: #9CA3AF; }}
QComboBox:focus, QDoubleSpinBox:focus {{ border-color: {TEXT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {CARD}; border: 1px solid {BORDER}; color: {TEXT};
    selection-background-color: #F3F4F6; selection-color: {TEXT}; outline: 0;
}}
QLineEdit#fen {{
    background: transparent; border: none; font-family: 'Consolas'; font-size: 11px;
    color: {TEXT}; padding: 0px;
}}

QTableWidget {{
    background: transparent; border: none; gridline-color: transparent;
    selection-background-color: #F3F4F6; color: {TEXT}; outline: 0;
}}
QTableWidget::item {{ padding: 2px 6px; border: none; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{
    background: #F9FAFB; color: {MUTED}; border: none;
    border-bottom: 1px solid {BORDER}; padding: 6px 6px;
    font-size: 11px; font-weight: 600;
}}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #D1D5DB; border-radius: 4px; min-height: 20px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
"""


class EvalBar(QWidget):
    """Thin evaluation gauge: the black fill grows with White's advantage."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(6)
        self.setToolTip("Evaluation: the black bar shows White's advantage")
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
        painter.setBrush(QColor("#E5E7EB"))
        painter.drawRoundedRect(rect, 3, 3)

        width = self._fraction * rect.width()
        if width > 1:
            painter.setBrush(QColor(TEXT))
            painter.drawRoundedRect(QRectF(0, 0, width, rect.height()), 3, 3)


class ToggleSwitch(QAbstractButton):
    """Small pill switch with its label drawn on the right."""

    def __init__(self, text: str = ""):
        super().__init__()
        self.setCheckable(True)
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        return QSize(34 + 8 + metrics.horizontalAdvance(self.text()) + 2, 26)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track_w, track_h = 34.0, 20.0
        top = (self.height() - track_h) / 2.0
        checked = self.isChecked()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(TEXT) if checked else QColor("#E5E7EB"))
        painter.drawRoundedRect(QRectF(0, top, track_w, track_h), track_h / 2, track_h / 2)
        if checked:
            knob_x = track_w - track_h + 2
        else:
            knob_x = 2.0
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QRectF(knob_x, top + 2, track_h - 4, track_h - 4))
        painter.setPen(QColor(TEXT if self.isEnabled() else "#9CA3AF"))
        painter.setFont(self.font())
        painter.drawText(QRectF(track_w + 8, 0, self.width() - track_w - 8, self.height()),
                         int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         self.text())


class RatingDelegate(QStyledItemDelegate):
    """Paints the Rating cell as a pill badge (dark for the top move)."""

    def paint(self, painter, option, index):
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        if not text or text == "—":
            super().paint(painter, option, index)
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(option.font)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        rect = QRectF(option.rect)
        top = text.strip().lower().startswith("best")
        pill_w = min(metrics.horizontalAdvance(text) + 18.0, rect.width() - 8.0)
        pill = QRectF(rect.left() + 4.0, rect.center().y() - 11.0, pill_w, 22.0)
        painter.setPen(QPen(QColor(TEXT if top else BORDER), 1))
        painter.setBrush(QColor(TEXT if top else "#F3F4F6"))
        painter.drawRoundedRect(pill.adjusted(0.5, 0.5, -0.5, -0.5), 11, 11)
        painter.setPen(QColor("#FFFFFF" if top else "#374151"))
        elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(pill_w - 8))
        painter.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), elided)
        painter.restore()


class OpeningCombo(QComboBox):
    """Combo box that paints an ``Opening: `` prefix in front of the selection.

    The item texts stay plain (``Engine only``, opening names) so the rest of
    the app and the tests keep reading the same values.
    """

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(FIELD_BORDER), 1))
        painter.setBrush(QColor(CARD))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(QColor(TEXT))
        painter.setFont(self.font())
        painter.drawText(QRectF(12, 0, self.width() - 40, self.height()),
                         int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         "Opening: " + self.currentText())
        pen = QPen(QColor(MUTED), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        cx, cy = self.width() - 18.0, self.height() / 2.0
        painter.drawPolyline(QPolygonF([QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2),
                                        QPointF(cx + 4, cy - 2)]))


class BoardView(QWidget):
    """Paints the recognised position as a clean 8x8 board.

    Squares are white / soft grey, ranks (1-8) sit in the left column and files
    (a-h) along the bottom row. White pieces are white with a dark outline,
    black pieces are solid dark.
    """

    _PIECES = {chess.PAWN: "♟", chess.KNIGHT: "♞", chess.BISHOP: "♝",
               chess.ROOK: "♜", chess.QUEEN: "♛", chess.KING: "♚"}

    def __init__(self):
        super().__init__()
        self._board = chess.Board()
        self._flipped = False
        self._placeholder: str | None = "Belum dikalibrasi\nklik Calibrate untuk memilih papan"
        self.setMinimumSize(280, 280)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(372, 372)

    def set_board(self, board: chess.Board, flipped: bool = False):
        self._board = board.copy()
        self._flipped = flipped
        self.update()

    def set_placeholder(self, text: str | None):
        self._placeholder = text
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = float(min(self.width(), self.height()))
        origin_x = (self.width() - side) / 2.0
        origin_y = (self.height() - side) / 2.0
        if self._placeholder is not None:
            rect = QRectF(origin_x + 1, origin_y + 1, side - 2, side - 2)
            painter.setPen(QPen(QColor(BORDER), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(QColor("#F9FAFB"))
            painter.drawRoundedRect(rect, 12, 12)
            painter.setPen(QColor("#9CA3AF"))
            font = QFont("Segoe UI")
            font.setPixelSize(13)
            painter.setFont(font)
            painter.drawText(rect.adjusted(16, 16, -16, -16),
                             int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                             self._placeholder)
            return

        cell = side / 8.0
        coord_font = QFont("Segoe UI")
        coord_font.setPixelSize(max(8, int(cell * 0.14)))
        rank_font = QFont("Segoe UI")
        rank_font.setPixelSize(max(8, int(cell * 0.14)))

        for row in range(8):
            for col in range(8):
                rank, file = (row, 7 - col) if self._flipped else (7 - row, col)
                square = chess.square(file, rank)
                x = origin_x + col * cell
                y = origin_y + row * cell
                light = (file + rank) % 2 == 0
                painter.fillRect(QRectF(x, y, cell + 0.5, cell + 0.5),
                                 QColor("#FFFFFF" if light else "#EBEDF0"))
                if col == 0:
                    painter.setFont(rank_font)
                    painter.setPen(QColor("#6B7280"))
                    painter.drawText(QRectF(x + 4, y + 1, cell - 8, cell * 0.22),
                                     int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                                     str(rank + 1))
                if row == 7:
                    painter.setFont(coord_font)
                    painter.setPen(QColor("#6B7280"))
                    painter.drawText(QRectF(x, y + cell * 0.79, cell - 4, cell * 0.18),
                                     int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom),
                                     "abcdefgh"[file])
                piece = self._board.piece_at(square)
                if piece is not None:
                    self._draw_piece(painter, piece, x + cell / 2.0, y + cell / 2.0, cell)

    @classmethod
    def _draw_piece(cls, painter: QPainter, piece: chess.Piece, cx: float, cy: float,
                    cell: float):
        glyph = cls._PIECES[piece.piece_type]
        font = QFont("Segoe UI Symbol")
        font.setPixelSize(int(cell * 0.95))
        path = QPainterPath()
        path.addText(0, 0, font, glyph)
        bounds = path.boundingRect()
        if bounds.width() <= 0 or bounds.height() <= 0:
            return
        target_w = cell * 0.56
        target_h = cell * 0.62
        scale = min(target_w / bounds.width(), target_h / bounds.height())
        painter.save()
        painter.translate(cx - (bounds.x() + bounds.width() / 2.0) * scale,
                          cy - (bounds.y() + bounds.height() / 2.0) * scale)
        painter.scale(scale, scale)
        if piece.color == chess.WHITE:
            painter.setBrush(QColor("#FFFFFF"))
            outline = max(1.3, cell * 0.022) / max(scale, 0.01)
            painter.setPen(QPen(QColor(TEXT), outline, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        else:
            painter.setBrush(QColor(TEXT))
            painter.setPen(QPen(QColor(TEXT), 1.2))
        painter.drawPath(path)
        painter.restore()


class CoachPanel(QWidget):
    calibrate_requested = Signal()
    sync_requested = Signal()
    analyze_requested = Signal()
    reset_requested = Signal()
    pause_toggled = Signal(bool)
    overlay_toggled = Signal(bool)
    settings_changed = Signal(dict)

    EXPANDED_SIZE = QSize(840, 780)
    COMPACT_SIZE = QSize(500, 680)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Chess Screen Coach")
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)
        self.setObjectName("root")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(480)
        self.resize(self.EXPANDED_SIZE)
        self._board_flipped = False
        self._calibrated = False
        self._build()
        self.set_status("Not calibrated — click Calibrate over a board showing the start position.", "warn")

    # ---- construction ---------------------------------------------------
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        root.addLayout(self._build_header())
        root.addWidget(self._build_status_banner())
        root.addWidget(self._build_verdict_card())
        root.addLayout(self._build_middle(), 1)
        root.addWidget(self._build_footer())

        self._fill_empty_table()

    # -- header
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        logo = QLabel()
        logo.setFixedSize(36, 36)
        logo.setPixmap(svg_pixmap("logo-knight.svg", 36, 36))
        logo.setToolTip("Chess Screen Coach")
        row.addWidget(logo)
        row.addSpacing(4)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("Chess Screen Coach")
        title.setObjectName("title")
        subtitle = QLabel("Screen-reading coach")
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
        self.board_btn.setIcon(svg_icon("icon-board.svg", 16))
        self.board_btn.setIconSize(QSize(16, 16))
        self.board_btn.setCheckable(True)
        self.board_btn.setChecked(True)
        self.board_btn.setMinimumHeight(36)
        self.board_btn.setToolTip("Show or hide the recognised chessboard")
        self.board_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.board_btn.toggled.connect(self.set_board_visible)
        row.addWidget(self.board_btn)

        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setIcon(svg_icon("icon-pause.svg", 16))
        self.pause_btn.setIconSize(QSize(16, 16))
        self.pause_btn.setCheckable(True)
        self.pause_btn.setMinimumHeight(36)
        self.pause_btn.setToolTip("Pause or resume the coach")
        self.pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_btn.toggled.connect(self._on_pause)
        row.addWidget(self.pause_btn)
        return row

    # -- cards
    def _card(self, margins=(16, 14, 16, 14), spacing=8) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(*margins)
        lay.setSpacing(spacing)
        return card

    def _section(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    def _build_status_banner(self) -> QFrame:
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        lay = QHBoxLayout(self.banner)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(10)
        self.status_icon = QLabel()
        self.status_icon.setFixedSize(16, 16)
        lay.addWidget(self.status_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        lay.addWidget(self.status, 1)
        return self.banner

    def _build_verdict_card(self) -> QFrame:
        self.verdict_card = self._card(margins=(14, 10, 14, 12), spacing=6)
        title = QLabel("Last move")
        title.setObjectName("muted")
        self.verdict_card.layout().addWidget(title)
        self.verdict = QLabel("")
        self.verdict.setWordWrap(True)
        self.verdict_card.layout().addWidget(self.verdict)
        self.verdict_card.setVisible(False)
        return self.verdict_card

    def _build_middle(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(14)
        self.board_card = self._build_board_card()
        row.addWidget(self.board_card)

        right = QVBoxLayout()
        right.setSpacing(12)
        right.addWidget(self._build_lines_card())
        right.addWidget(self._build_settings_card())
        right.addStretch(1)
        right.addLayout(self._build_actions())
        row.addLayout(right, 1)
        return row

    def _build_board_card(self) -> QFrame:
        self.board_card = self._card(margins=(12, 12, 12, 12), spacing=8)
        self.board_card.setFixedWidth(396)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self._section("Position"))
        head.addStretch(1)
        self.turn_lbl = QLabel("White to move")
        self.turn_lbl.setObjectName("muted")
        head.addWidget(self.turn_lbl)
        self.board_sync_btn = QPushButton()
        self.board_sync_btn.setObjectName("iconBtn")
        self.board_sync_btn.setIcon(svg_icon("icon-sync.svg", 14))
        self.board_sync_btn.setIconSize(QSize(14, 14))
        self.board_sync_btn.setFixedSize(28, 28)
        self.board_sync_btn.setToolTip("Sync the position from the screen")
        self.board_sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.board_sync_btn.clicked.connect(self.sync_requested)
        head.addWidget(self.board_sync_btn)
        self.board_card.layout().addLayout(head)

        self.board_view = BoardView()
        self.board_card.layout().addWidget(self.board_view, 1)
        return self.board_card

    def _build_lines_card(self) -> QFrame:
        card = self._card(margins=(16, 14, 16, 12), spacing=8)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self._section("Engine lines"))
        self.analyzing_lbl = QLabel("Analyzing...")
        self.analyzing_lbl.setObjectName("muted")
        self.analyzing_lbl.setVisible(False)
        head.addWidget(self.analyzing_lbl)
        head.addStretch(1)
        self.best_move = QLabel("—")
        self.best_move.setObjectName("big")
        head.addWidget(self.best_move)
        self.best_eval = QLabel("")
        self.best_eval.setObjectName("evalPill")
        self.best_eval.setVisible(False)
        head.addWidget(self.best_eval)
        card.layout().addLayout(head)

        self.eval_bar = EvalBar()
        card.layout().addWidget(self.eval_bar)

        self.table = QTableWidget(4, 4)
        self.table.setHorizontalHeaderLabels(["#", "Move", "Eval", "Rating"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setAlternatingRowColors(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = self.table.horizontalHeader()
        header.setFixedHeight(32)
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(2, 78)
        self.table.setColumnWidth(3, 118)
        for col, align in enumerate((Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignLeft,
                                    Qt.AlignmentFlag.AlignRight, Qt.AlignmentFlag.AlignLeft)):
            item = self.table.horizontalHeaderItem(col)
            if item is not None:
                item.setTextAlignment(int(align | Qt.AlignmentFlag.AlignVCenter))
        for r in range(4):
            self.table.setRowHeight(r, 36)
        self.table.setFixedHeight(32 + 4 * 36 + 4)
        self._rating_delegate = RatingDelegate(self.table)
        self.table.setItemDelegateForColumn(3, self._rating_delegate)
        card.layout().addWidget(self.table)
        return card

    def _build_settings_card(self) -> QFrame:
        card = self._card(margins=(16, 14, 16, 14), spacing=10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.mode = QComboBox()
        self.mode.addItems(["Auto", "I play White", "I play Black", "Both sides"])
        self.mode.setMinimumHeight(36)
        self.mode.setToolTip("Who you are. Auto follows the side at the bottom "
                             "of the calibrated board.")
        self.mode.currentIndexChanged.connect(self._emit_settings)

        self.arrows = QComboBox()
        self.arrows.addItems(["Best only", "Best + top 3"])
        self.arrows.setMinimumHeight(36)
        self.arrows.setToolTip("How many candidate moves the arrows show")
        self.arrows.currentIndexChanged.connect(self._emit_settings)

        self.think = QDoubleSpinBox()
        self.think.setRange(0.1, 5.0)
        self.think.setDecimals(2)
        self.think.setSingleStep(0.1)
        self.think.setValue(0.4)
        self.think.setSuffix(" s")
        self.think.setMinimumHeight(36)
        self.think.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.think.setToolTip("How long the engine thinks on each position")
        self.think.valueChanged.connect(self._emit_settings)

        for col, (text, widget) in enumerate((("Side", self.mode),
                                              ("Arrows", self.arrows),
                                              ("Think time", self.think))):
            label = QLabel(text)
            label.setObjectName("muted")
            grid.addWidget(label, 0, col)
            grid.addWidget(widget, 1, col)
            grid.setColumnStretch(col, 1)

        toggles = QHBoxLayout()
        toggles.setSpacing(20)
        self.overlay_chk = ToggleSwitch("Show arrows")
        self.overlay_chk.setChecked(True)
        self.overlay_chk.setToolTip("Draw the suggested moves over the board")
        self.overlay_chk.toggled.connect(self.overlay_toggled)
        toggles.addWidget(self.overlay_chk)

        self.hide_chk = ToggleSwitch("Hide from capture")
        self.hide_chk.setChecked(True)
        self.hide_chk.setEnabled(False)
        self.hide_chk.setToolTip(
            "Hide the arrows from screen capture so the coach does not read them "
            "as board content.")
        toggles.addWidget(self.hide_chk)
        toggles.addStretch(1)
        grid.addLayout(toggles, 2, 0, 1, 3)

        self.opening = OpeningCombo()
        self.opening.setMinimumHeight(36)
        self.opening.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.opening.addItem("Engine only")
        self._opening_items = [("Engine only", None)]
        for o in OPENINGS:
            self.opening.addItem(o.name)
            self._opening_items.append((o.name, o.name_id))
        self.opening.currentIndexChanged.connect(self._emit_settings)
        self.opening.setToolTip("Opening book used in addition to the engine")
        grid.addWidget(self.opening, 3, 0, 1, 3)
        card.layout().addLayout(grid)

        # Kept for API/tests; the combo box itself shows the "Opening: ..." text.
        self.opening_status = QLabel("Opening: Engine only")
        self.opening_status.setObjectName("muted")
        self.opening_status.setVisible(False)
        card.layout().addWidget(self.opening_status)
        return card

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        self.calibrate_btn = QPushButton("Calibrate")
        self.calibrate_btn.setObjectName("primary")
        self.calibrate_btn.setIcon(svg_icon("icon-calibrate.svg", 16))
        self.calibrate_btn.setIconSize(QSize(16, 16))
        self.calibrate_btn.setMinimumHeight(38)
        self.calibrate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.calibrate_btn.setToolTip(
            "Calibrate: drag a box around a board showing the start position")
        self.calibrate_btn.clicked.connect(self.calibrate_requested)
        row.addWidget(self.calibrate_btn)
        row.addStretch(1)

        self.sync_btn = QPushButton("Sync")
        self.sync_btn.setIcon(svg_icon("icon-sync.svg", 16))
        self.sync_btn.setIconSize(QSize(16, 16))
        self.sync_btn.setMinimumHeight(38)
        self.sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_btn.setToolTip("Sync the position from the screen")
        self.sync_btn.clicked.connect(self.sync_requested)
        row.addWidget(self.sync_btn)

        self.analyse_btn = QPushButton("Analyze")
        self.analyse_btn.setIcon(svg_icon("icon-analyze.svg", 16))
        self.analyse_btn.setIconSize(QSize(16, 16))
        self.analyse_btn.setMinimumHeight(38)
        self.analyse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analyse_btn.setToolTip("Analyse the current position now")
        self.analyse_btn.clicked.connect(self.analyze_requested)
        row.addWidget(self.analyse_btn)

        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setIcon(svg_icon("icon-reset.svg", 16))
        self.reset_btn.setIconSize(QSize(16, 16))
        self.reset_btn.setMinimumHeight(38)
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.setToolTip(
            "Reset the tracked board to the starting position, then sync from the screen")
        self.reset_btn.clicked.connect(self.reset_board_requested)
        row.addWidget(self.reset_btn)
        return row

    def _build_footer(self) -> QFrame:
        footer = QFrame()
        footer.setObjectName("footer")
        lay = QVBoxLayout(footer)
        lay.setContentsMargins(14, 9, 14, 9)
        lay.setSpacing(2)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.fen = QLineEdit()
        self.fen.setObjectName("fen")
        self.fen.setReadOnly(True)
        self.fen.setFont(QFont("Consolas", 9))
        self.fen.setToolTip("Recognised position (FEN)")
        self.fen.setMinimumWidth(80)
        self.fen.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        top.addWidget(self.fen, 1)

        self.copy_hint = QLabel("Copied")
        self.copy_hint.setObjectName("muted")
        self.copy_hint.setVisible(False)
        top.addWidget(self.copy_hint)

        self.copy_btn = QPushButton()
        self.copy_btn.setObjectName("iconBtn")
        self.copy_btn.setIcon(svg_icon("icon-copy.svg", 14))
        self.copy_btn.setIconSize(QSize(14, 14))
        self.copy_btn.setFixedSize(26, 26)
        self.copy_btn.setToolTip("Copy the FEN to the clipboard")
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.clicked.connect(self.copy_fen)
        top.addWidget(self.copy_btn)
        lay.addLayout(top)

        self.hotkey_hint = QLabel(
            "Hotkeys: Ctrl+Alt+O arrows · Ctrl+Alt+B panel · Ctrl+Alt+P pause")
        self.hotkey_hint.setObjectName("muted")
        self.hotkey_hint.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.hotkey_hint.setWordWrap(True)
        lay.addWidget(self.hotkey_hint)
        return footer

    # ---- panel API ------------------------------------------------------
    def set_status(self, message: str, kind: str = "info"):
        palette = {
            "ok": ("#F0FDF4", "#BBF7D0", "#16A34A"),
            "warn": ("#FEF9EC", "#F5E1A4", "#B45309"),
            "error": ("#FEF2F2", "#FECACA", "#DC2626"),
            "info": ("#FFFFFF", "#E5E7EB", "#6B7280"),
        }
        background, border, icon_color = palette.get(kind, palette["info"])
        self.banner.setStyleSheet(
            f"QFrame#banner {{ background: {background}; border: 1px solid {border};"
            f" border-radius: 10px; }}")
        self.status_icon.setPixmap(svg_pixmap("icon-warn.svg", 16, 16, icon_color))
        self.status.setText(message)

    def set_calibrated(self, calibrated: bool = True):
        self._calibrated = calibrated
        self.board_view.set_placeholder(
            None if calibrated else "Belum dikalibrasi\nklik Calibrate untuk memilih papan")

    def set_analyzing(self, analyzing: bool):
        self.analyzing_lbl.setVisible(analyzing)

    def set_board(self, board: chess.Board, flipped: bool = False):
        """Show the recognised position, bottom side first like the site."""
        self._board_flipped = flipped
        self.fen.setText(board.fen())
        self.board_view.set_board(board, flipped)
        self.turn_lbl.setText(
            "Black to move" if board.turn == chess.BLACK else "White to move")

    def copy_fen(self):
        QApplication.clipboard().setText(self.fen.text())
        self.copy_hint.setVisible(True)
        QTimer.singleShot(1500, lambda: self.copy_hint.setVisible(False))

    def set_board_visible(self, visible: bool):
        """Toggle the Position card: expanded (board) vs compact (no board)."""
        self.board_card.setVisible(visible)
        if self.board_btn.isChecked() != visible:
            self.board_btn.blockSignals(True)
            self.board_btn.setChecked(visible)
            self.board_btn.blockSignals(False)
        if visible:
            if self.width() < self.EXPANDED_SIZE.width():
                self.resize(self.EXPANDED_SIZE.width(),
                            max(self.height(), self.EXPANDED_SIZE.height()))
        else:
            if self.width() > self.COMPACT_SIZE.width():
                self.resize(self.COMPACT_SIZE.width(),
                            max(self.height(), self.COMPACT_SIZE.height()))
        self.updateGeometry()

    def _fill_empty_table(self):
        for r in range(4):
            for c in range(4):
                item = QTableWidgetItem("—" if c else str(r + 1))
                item.setTextAlignment(int(self._cell_align(c)))
                self.table.setItem(r, c, item)

    @staticmethod
    def _cell_align(col: int):
        return {
            0: Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            1: Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            2: Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            3: Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        }[col]

    def set_analysis(self, payload: dict):
        rows = payload.get("candidates") or []
        if rows:
            self.best_move.setText(rows[0]["san"])
            self.best_eval.setText(rows[0]["white_cp_text"])
            self.best_eval.setVisible(True)
            cp = rows[0]["cp"]
            if payload.get("turn") == "Black":
                cp = -cp
            self.eval_bar.set_cp(cp)
        else:
            self.best_move.setText("—")
            self.best_eval.setText("")
            self.best_eval.setVisible(False)
            self.eval_bar.set_cp(None)

        self.table.setRowCount(max(4, len(rows)))
        if self.table.rowCount() > 4:
            for r in range(4, self.table.rowCount()):
                self.table.setRowHeight(r, 36)
        for r in range(self.table.rowCount()):
            for c in range(4):
                if self.table.item(r, c) is None:
                    self.table.setItem(r, c, QTableWidgetItem(""))
        for r, row in enumerate(rows):
            values = (str(r + 1), row["san"], row["white_cp_text"],
                      f"{row['tag']} {row['label']}" if row["tag"] in ("!!", "!") else row["label"])
            for c, value in enumerate(values):
                item = self.table.item(r, c)
                item.setText(value)
                item.setToolTip(row.get("pv", ""))
                item.setTextAlignment(int(self._cell_align(c)))
                item.setForeground(QColor(TEXT if r == 0 else "#374151"))
                font = item.font()
                font.setFamily("Consolas" if c == 2 else "Segoe UI")
                font.setBold(r == 0 and c in (1, 3))
                item.setFont(font)
                if c == 3:
                    item.setBackground(QColor("#F3F4F6" if r == 0 else "#FFFFFF"))
        for r in range(len(rows), self.table.rowCount()):
            for c in range(4):
                item = self.table.item(r, c)
                item.setText("—" if c else str(r + 1))
                item.setToolTip("")
                item.setData(Qt.ItemDataRole.BackgroundRole, None)
                item.setForeground(QColor("#9CA3AF"))
                item.setTextAlignment(int(self._cell_align(c)))
        if payload.get("note"):
            self.set_status(payload["note"], "info")

        opening = payload.get("opening") or {}
        name = opening.get("name")
        in_book = opening.get("in_book", False)
        if name and in_book:
            self.opening_status.setText(f"Opening: {name} — in book")
        elif name:
            self.opening_status.setText(f"Opening: {name}")
        else:
            self.opening_status.setText("Opening: Engine only")

    def set_verdict(self, verdict: dict):
        self.verdict_card.setVisible(True)
        text = (f"{verdict_title(verdict['label'], verdict['tag'])}  ·  "
                f"{verdict['detail']}  ·  {verdict['why']}")
        self.verdict.setText(text)
        color = QColor(verdict["color"])
        fg = TEXT if color.lightness() > 170 else "#FFFFFF"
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
                "background: #FEF9EC; border: 1px solid #F5E1A4;"
                " border-radius: 12px; padding: 4px 11px; color: #B45309;"
                " font-size: 11px; font-weight: 600;")
            self.capture_pill.setToolTip(
                "Not supported on this Windows build — the overlay will blink "
                "during capture instead.")
            self.hide_chk.setToolTip(
                "Not supported on this Windows build — the overlay will blink "
                "during capture instead.")

    # ---- internals ------------------------------------------------------
    def reset_board_requested(self):
        """Ask the app to reset the tracked board and sync from the screen."""
        self.reset_requested.emit()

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
    """Light-theme HTML table of the position (kept for exports and tests)."""
    glyphs = {chess.PAWN: "♙", chess.KNIGHT: "♘", chess.BISHOP: "♗",
              chess.ROOK: "♖", chess.QUEEN: "♕", chess.KING: "♔"}
    rows = []
    for row in range(8):
        cells = []
        for col in range(8):
            # "flipped" mirrors the board so the player's own side is at the bottom.
            rank, file = (row, 7 - col) if flipped else (7 - row, col)
            piece = board.piece_at(chess.square(file, rank))
            bg = "#FFFFFF" if (file + rank) % 2 == 0 else "#EBEDF0"
            symbol = glyphs[piece.piece_type] if piece else "&nbsp;"
            fg = "#111318" if piece and piece.color == chess.BLACK else "#374151"
            weight = " font-weight='700';" if piece and piece.color == chess.BLACK else ""
            cells.append(f'<td width="23" height="23" align="center" valign="middle"'
                         f' bgcolor="{bg}" style="{weight}">'
                         f'<font color="{fg}">{symbol}</font></td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return ('<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
            ' font-family:Segoe UI Symbol; font-size:18px;">' + "".join(rows) + "</table>")
