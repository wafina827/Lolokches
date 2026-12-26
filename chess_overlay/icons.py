"""Load the bundled SVG icons and render them to pixmaps.

The SVGs live in the project's ``assets`` folder (and inside the PyInstaller
bundle when the app is packaged). Rendering them through ``QSvgRenderer`` keeps
the icons crisp at any size and lets us recolour the monochrome outlines.
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


def asset_dir() -> str:
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return os.path.join(bundled, "assets")
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")


def asset_path(name: str) -> str:
    return os.path.join(asset_dir(), name)


def svg_pixmap(name: str, width: int, height: int | None = None, color: str | None = None) -> QPixmap:
    """Render ``name`` (e.g. ``icon-sync.svg``) to a transparent pixmap.

    ``color`` swaps the neutral icon stroke/fill colour for another hex value.
    """
    height = height or width
    path = asset_path(name)
    data = QByteArray()
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return QPixmap(width, height)
    if color:
        text = bytes(data).replace(b"#6B7280", color.encode("ascii"))
        data = QByteArray(text)
    image = QImage(width * 2, height * 2, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(data)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(2.0)
    return pixmap


def svg_icon(name: str, size: int = 16, color: str | None = None) -> QIcon:
    icon = QIcon()
    icon.addPixmap(svg_pixmap(name, size, size, color))
    return icon
