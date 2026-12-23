"""Map Qt logical coordinates to physical screen pixels for capture.

Qt positions windows and mouse events in device-independent pixels, while the
screen grabber (mss) works in physical pixels. On a single 100%-scaled display
the two are identical; with Windows display scaling or several monitors they
differ, and a simple `x * dpr` conversion lands the capture box on the wrong
part of the screen. These helpers map rectangles through each screen's real
logical and physical bounds.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScreenMap:
    name: str
    logical: tuple = (0, 0, 1920, 1080)     # x, y, w, h in Qt logical pixels
    physical: tuple = (0, 0, 1920, 1080)    # x, y, w, h in physical pixels
    dpr: float = 1.0


def _scale_axis(logical_len: float, physical_len: float, fallback: float) -> float:
    if logical_len > 0:
        return physical_len / logical_len
    return fallback or 1.0


def _pick_screen(rect: tuple, screens: list, physical: bool) -> ScreenMap:
    x, y, w, h = rect
    cx, cy = x + w / 2.0, y + h / 2.0
    best, best_overlap = None, -1.0
    for screen in screens:
        sx, sy, sw, sh = screen.physical if physical else screen.logical
        if sx <= cx <= sx + sw and sy <= cy <= sy + sh:
            return screen
        ox = max(0.0, min(x + w, sx + sw) - max(x, sx))
        oy = max(0.0, min(y + h, sy + sh) - max(y, sy))
        overlap = ox * oy
        if overlap > best_overlap:
            best, best_overlap = screen, overlap
    if best is None:
        raise ValueError("No screens available")
    return best


def logical_to_physical_rect(rect: tuple, screens: list) -> tuple:
    """Convert a Qt logical rectangle (x, y, w, h) to physical pixels."""
    screen = _pick_screen(rect, screens, physical=False)
    x, y, w, h = rect
    lx, ly, lw, lh = screen.logical
    px, py, pw, ph = screen.physical
    fx = _scale_axis(lw, pw, screen.dpr)
    fy = _scale_axis(lh, ph, screen.dpr)
    return (int(round(px + (x - lx) * fx)), int(round(py + (y - ly) * fy)),
            int(round(w * fx)), int(round(h * fy)))


def physical_to_logical_rect(rect: tuple, screens: list) -> tuple:
    """Convert a physical-pixel rectangle (x, y, w, h) to Qt logical pixels."""
    screen = _pick_screen(rect, screens, physical=True)
    x, y, w, h = rect
    lx, ly, lw, lh = screen.logical
    px, py, pw, ph = screen.physical
    fx = _scale_axis(pw, lw, screen.dpr)
    fy = _scale_axis(ph, lh, screen.dpr)
    return (int(round(lx + (x - px) * fx)), int(round(ly + (y - py) * fy)),
            int(round(w * fx)), int(round(h * fy)))


# ---------------------------------------------------------------------------
# Qt / Windows discovery
# ---------------------------------------------------------------------------
def _win_monitors() -> dict:
    """Physical monitor rectangles keyed by device name, e.g. `\\\\.\\DISPLAY1`."""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return {}

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                    ("rcWork", RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", wintypes.WCHAR * 32)]

    found = {}
    try:
        user32 = ctypes.windll.user32
        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
            ctypes.POINTER(RECT), wintypes.LPARAM)

        def callback(hmonitor, hdc, rect_ptr, data):
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
                r = info.rcMonitor
                found[str(info.szDevice).casefold()] = (
                    int(r.left), int(r.top), int(r.right - r.left),
                    int(r.bottom - r.top))
            return True

        user32.EnumDisplayMonitors(0, None, MONITORENUMPROC(callback), 0)
    except Exception:
        return {}
    return found


def screen_maps_qt() -> list:
    """Current Qt screens with their logical and physical rectangles."""
    try:
        from PySide6.QtGui import QGuiApplication
    except Exception:
        return []
    app = QGuiApplication.instance()
    if app is None:
        return []
    monitors = _win_monitors()
    screens = []
    for screen in app.screens():
        g = screen.geometry()
        dpr = float(screen.devicePixelRatio()) or 1.0
        logical = (int(g.x()), int(g.y()), int(g.width()), int(g.height()))
        phys = monitors.get(str(screen.name()).casefold())
        if phys is None:
            phys = (int(round(g.x() * dpr)), int(round(g.y() * dpr)),
                    int(round(g.width() * dpr)), int(round(g.height() * dpr)))
        screens.append(ScreenMap(str(screen.name()), logical, phys, dpr))
    if not screens:
        return [ScreenMap("default")]
    return screens


def logical_rect_to_physical(rect: tuple) -> tuple:
    screens = screen_maps_qt()
    return logical_to_physical_rect(rect, screens)


def physical_rect_to_logical(rect: tuple) -> tuple:
    screens = screen_maps_qt()
    return physical_to_logical_rect(rect, screens)
