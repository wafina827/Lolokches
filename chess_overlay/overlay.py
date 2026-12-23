"""Transparent, click-through arrow overlay + one-shot calibration rectangle.

The overlay covers the whole virtual desktop, never takes mouse input, and is
marked `WDA_EXCLUDEFROMCAPTURE` on Windows so it is invisible to screenshots /
recordings / our own screen capture (no feedback loop).
"""
from __future__ import annotations

import ctypes
import math
from dataclasses import dataclass

import chess
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QGuiApplication, QPainter,
                           QPainterPath, QPen, QPolygonF)
from PySide6.QtWidgets import QWidget

from .engine import verdict_title
from .recognizer import Geometry

WDA_EXCLUDEFROMCAPTURE = 0x00000011


@dataclass
class Arrow:
    from_sq: int
    to_sq: int
    color: str = "#51d66a"
    tag: str = ""
    weight: float = 1.0      # 1.0 = main arrow, 0.6 = alternative


def _trim(a: QPointF, b: QPointF, amount: float) -> QPointF:
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = math.hypot(dx, dy) or 1.0
    return QPointF(a.x() + dx / length * amount, a.y() + dy / length * amount)


def arrow_path(geom: Geometry, flipped: bool, from_sq: int, to_sq: int,
               start_trim: float = 0.30, end_trim: float = 0.20) -> list:
    """Screen-space polyline for a move: start, (elbow for knights), tip.

    Trims both ends so the arrow starts outside the moving piece and stops
    just before the destination piece. Pulled out as a pure function so the
    geometry is unit-tested without a display.
    """
    fx, fy = geom.center(*divmod_sq(from_sq), flipped=flipped)
    tx, ty = geom.center(*divmod_sq(to_sq), flipped=flipped)
    start, end = QPointF(fx, fy), QPointF(tx, ty)
    df = abs(chess.square_file(from_sq) - chess.square_file(to_sq))
    dr = abs(chess.square_rank(from_sq) - chess.square_rank(to_sq))
    elbow = None
    if (df, dr) in ((1, 2), (2, 1)):
        elbow = QPointF(tx, fy) if abs(tx - fx) > abs(ty - fy) else QPointF(fx, ty)
    sq = min(geom.square_w, geom.square_h)
    trimmed_start = _trim(start, elbow or end, sq * start_trim)
    trimmed_end = _trim(end, elbow or start, sq * end_trim)
    points = [trimmed_start]
    if elbow is not None:
        points.append(elbow)
    points.append(trimmed_end)
    return points


def divmod_sq(sq: int):
    return chess.square_file(sq), chess.square_rank(sq)


def virtual_desktop_rect() -> QRect:
    rect = QRect()
    for screen in QGuiApplication.screens():
        rect = rect.united(screen.geometry())
    return rect


class OverlayWindow(QWidget):
    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWindowTitle("Chess Screen Coach Overlay")
        self.setGeometry(virtual_desktop_rect())

        self.geometry_board: Geometry | None = None
        self.flipped = False
        self.arrows: list[Arrow] = []
        self.verdict = None          # (label, tag, color, detail)
        self.test_patch: QRect | None = None
        self.excluded_from_capture = False

    # ---- state ----------------------------------------------------------
    def set_board(self, geometry: Geometry, flipped: bool) -> None:
        self.geometry_board = geometry
        self.flipped = flipped
        self.update()

    def set_arrows(self, arrows: list) -> None:
        # Accept both Arrow objects and the dict payloads the worker emits.
        self.arrows = [a if isinstance(a, Arrow) else Arrow(**a)
                       for a in (arrows or [])]
        self.update()

    def set_verdict(self, verdict) -> None:
        self.verdict = verdict
        self.update()

    def set_test_patch(self, rect: QRect | None) -> None:
        self.test_patch = rect
        self.update()

    def show_overlay(self, visible: bool) -> None:
        self.setVisible(visible)

    # ---- Windows capture exclusion -------------------------------------
    def apply_capture_exclusion(self) -> bool:
        """Hide this window from screen capture (Win10 2004+). Returns success."""
        if not hasattr(ctypes, "windll"):
            return False
        try:
            hwnd = int(self.winId())
            ok = ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            self.excluded_from_capture = bool(ok)
            return bool(ok)
        except Exception:
            return False

    # ---- painting ------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Board geometry is in global logical coordinates; the window may sit
        # anywhere on the virtual desktop (or be moved by Windows after show).
        origin = self.geometry().topLeft()
        painter.translate(-origin.x(), -origin.y())

        if self.test_patch is not None:
            painter.fillRect(self.test_patch, QColor(255, 0, 255, 255))

        if self.geometry_board is not None:
            self._paint_arrows(painter)
        if self.verdict is not None:
            self._paint_verdict(painter)

    def _paint_arrows(self, painter: QPainter):
        geom = self.geometry_board
        sq = min(geom.square_w, geom.square_h)
        for arrow in self.arrows:
            points = arrow_path(geom, self.flipped, arrow.from_sq, arrow.to_sq)
            path = QPainterPath(points[0])
            for pt in points[1:]:
                path.lineTo(pt)
            width = sq * (0.20 if arrow.weight >= 1.0 else 0.11)
            color = QColor(arrow.color)

            # dark outline for contrast on light boards
            outline = QPen(QColor(0, 0, 0, 90), width + max(3.0, width * 0.35),
                           Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                           Qt.PenJoinStyle.RoundJoin)
            painter.setPen(outline)
            painter.drawPath(path)

            pen = QPen(QColor(color.red(), color.green(), color.blue(), 235), width,
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

            # arrow head
            head = points[-1]
            prev = points[-2]
            angle = math.atan2(head.y() - prev.y(), head.x() - prev.x())
            size = width * 1.9
            poly = QPolygonF([
                QPointF(head),
                QPointF(head.x() - size * math.cos(angle - 0.48),
                        head.y() - size * math.sin(angle - 0.48)),
                QPointF(head.x() - size * math.cos(angle) * 0.6,
                        head.y() - size * math.sin(angle) * 0.6),
                QPointF(head.x() - size * math.cos(angle + 0.48),
                        head.y() - size * math.sin(angle + 0.48)),
            ])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color.red(), color.green(), color.blue(), 235))
            painter.drawPolygon(poly)

            if arrow.tag:
                self._paint_tag(painter, points[-1], arrow.tag, color, width, sq)

    def _paint_tag(self, painter: QPainter, tip: QPointF, tag: str, color: QColor,
                   width: float, sq: float):
        font = QFont("Segoe UI", max(9, int(sq * 0.20)), QFont.Weight.Bold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text_w = metrics.horizontalAdvance(tag) + 10
        text_h = metrics.height() + 2
        half = width * 0.9
        origin = QPointF(tip.x() + half + 4, tip.y() - half - text_h)
        rect = QRectF(origin.x(), origin.y(), text_w, text_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color.red(), color.green(), color.blue(), 245))
        painter.drawRoundedRect(rect, 5, 5)
        text_color = QColor("black") if color.lightness() > 150 else QColor("white")
        painter.setPen(text_color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, tag)

    def _paint_verdict(self, painter: QPainter):
        if self.geometry_board is None:
            return
        label, tag, color_hex, detail = self.verdict
        text = verdict_title(label, tag) + (f"   {detail}" if detail else "")
        font = QFont("Segoe UI", 13, QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        w = metrics.horizontalAdvance(text) + 28
        h = metrics.height() + 14
        g = self.geometry_board
        x = g.x
        y = g.y + g.h + 10
        screen = self.geometry()
        if y + h > screen.bottom():
            y = g.y - h - 10
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color_hex))
        painter.drawRoundedRect(QRectF(x, y, w, h), 8, 8)
        painter.setPen(QColor("black") if QColor(color_hex).lightness() > 150
                       else QColor("white"))
        painter.drawText(QRectF(x, y, w, h), Qt.AlignmentFlag.AlignCenter, text)


class CalibrationOverlay(QWidget):
    """Full-desktop dimmed window where the user drags a box around the board."""

    rect_selected = Signal(QRect)
    cancelled = Signal()

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(virtual_desktop_rect())
        self.start = None
        self.current = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.start = event.globalPosition().toPoint()
            self.current = self.start
            self.update()

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.current = event.globalPosition().toPoint()
            self.update()

    def mouseReleaseEvent(self, event):
        if self.start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        rect = QRect(self.start, event.globalPosition().toPoint()).normalized()
        if rect.width() < 160 or rect.height() < 160:
            # Accidental click / tiny drag: stay in calibration so the user
            # can simply drag again instead of having to restart it.
            self.start = None
            self.current = None
            self.update()
            return
        self.close()
        self.rect_selected.emit(rect)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            self.cancelled.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(8, 10, 16, 150))
        hint = "Drag a box around the chess board — it must show the STARTING position"
        painter.setPen(QColor(255, 255, 255, 245))
        painter.setFont(QFont("Segoe UI", 18, QFont.Weight.DemiBold))
        painter.drawText(self.rect().adjusted(0, 40, 0, 0),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, hint)
        painter.setFont(QFont("Segoe UI", 11))
        painter.drawText(self.rect().adjusted(0, 84, 0, 0),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                         "A small border or margin is trimmed automatically.  "
                         "Then pick which colour is at the bottom.   Esc = cancel")
        if self.start is not None and self.current is not None:
            rect = QRect(self.start, self.current).normalized()
            rect = QRect(rect.topLeft() - self.geometry().topLeft(), rect.size())
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(rect, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor(0, 220, 255), 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            painter.setPen(QColor(0, 220, 255))
            painter.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            painter.drawText(rect.adjusted(0, 0, 0, 0).translated(6, -6),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                             f"{rect.width()} x {rect.height()}")
