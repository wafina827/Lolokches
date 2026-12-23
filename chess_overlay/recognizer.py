"""Screen capture + square recognition.

Templates are *learned* from your own board: you show the starting position,
the tool locates the 8x8 grid inside the dragged box (trimming any board frame
or margin), stores a normalised (mean-subtracted) image of each piece type, then
classifies every square by normalised cross-correlation against those
templates. Correlation is searched over a small window, so a box that is a few
pixels off — or a piece theme that does not fill its square exactly — still
matches. Mean subtraction makes the match insensitive to light/dark squares and
last-move/selection tints, and a foreground check recognises empty squares
(including the small legal-move dots sites draw) before any piece template.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass

import chess
import cv2
import numpy as np

from .capture import grab_screen
from .tracker import OBS_UNKNOWN

T = 32                    # template size in pixels
PATCH = 42                # cell patch size searched against the template
TEMPLATE_FRAC = 0.76      # fraction of a square covered by its template
DOT_MAX = 0.15            # foreground coverage below this = empty/dot/coords
PIECE_CORR = 0.55         # minimum normalised correlation for a piece
EMPTY_MARGIN = 1.8        # multiplier on calibration noise for empty squares


@dataclass
class Geometry:
    """Board rectangle in screen pixels."""
    x: int = 0
    y: int = 0
    w: int = 800
    h: int = 800

    @property
    def square_w(self) -> float:
        return self.w / 8

    @property
    def square_h(self) -> float:
        return self.h / 8

    def screen_rect(self, file: int, rank: int, flipped: bool = False):
        col = 7 - file if flipped else file
        row = rank if flipped else 7 - rank
        return (self.x + col * self.square_w, self.y + row * self.square_h,
                self.square_w, self.square_h)

    def center(self, file: int, rank: int, flipped: bool = False):
        rx, ry, rw, rh = self.screen_rect(file, rank, flipped)
        return rx + rw / 2, ry + rh / 2

    def to_dict(self):
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_dict(cls, d):
        return cls(int(d["x"]), int(d["y"]), int(d["w"]), int(d["h"]))


def _screen_row_col(square: int, flipped: bool) -> tuple:
    file, rank = chess.square_file(square), chess.square_rank(square)
    col = 7 - file if flipped else file
    row = rank if flipped else 7 - rank
    return row, col


# ---------------------------------------------------------------------------
# Board grid detection inside a calibration capture
# ---------------------------------------------------------------------------
_MIN_SQUARE = 12.0     # smallest square size (px) considered
_MIN_CHECKER = 8.0     # minimum grey contrast between light and dark squares
_COMB_KS = np.arange(1, 8)


def _dilate_profile(profile: np.ndarray, k: int = 5) -> np.ndarray:
    """Widen each profile peak by a couple of pixels for the coarse search."""
    return cv2.dilate(profile.astype(np.float32).reshape(-1, 1),
                      np.ones((k, 1), np.uint8)).reshape(-1).astype(np.float64)


def _comb_min(profile: np.ndarray, p: float, origins: np.ndarray,
              radius: int) -> np.ndarray:
    """Bottleneck edge strength across the 7 inner square boundaries.

    Every candidate grid must show all seven boundaries (not just a lucky few
    UI lines), so the score is the *weakest* boundary under a +-radius pixel
    search. A true board grid has seven equally strong boundaries.
    """
    n = profile.size
    pos = origins[:, None] + _COMB_KS[None, :] * p - 1.0
    idx = np.clip(np.rint(pos).astype(np.int32), 0, n - 1)
    v = np.zeros_like(idx, dtype=np.float64)
    for d in range(-radius, radius + 1):
        v = np.maximum(v, profile[np.clip(idx + d, 0, n - 1)])
    inside = (pos >= 0) & (pos <= n - 1)
    v = np.where(inside, v, 0.0)
    return v.min(axis=1)


def _coarse_axis(smooth: np.ndarray, length: int, p: float) -> float:
    hi = length + 1 - 8.0 * p
    if hi < -0.5:
        return -1.0
    origins = np.arange(0.0, hi + 1e-9, 1.0)
    idx = np.clip(np.rint(origins[:, None] + _COMB_KS[None, :] * p - 1.0).astype(np.int32),
                  0, smooth.size - 1)
    return float(smooth[idx].min(axis=1).max())


def _refine_axis(profile: np.ndarray, p0: float) -> tuple:
    """Refine the square size and the edge grid along one axis."""
    length = profile.size
    best_score, best_origin, tie = -1.0, 0.0, []
    for p in np.arange(p0 - 0.75, p0 + 0.751, 0.05):
        if p < _MIN_SQUARE - 1.0 or 8.0 * p > length + 1.5:
            continue
        hi = length + 1 - 8.0 * p
        if hi < -0.5:
            continue
        origins = np.arange(0.0, hi + 1e-9, 0.5)
        if origins.size == 0:
            continue
        vals = _comb_min(profile, p, origins, 1)
        i = int(np.argmax(vals))
        v = float(vals[i])
        if v > best_score + 1e-6:
            best_score, best_origin, tie = v, float(origins[i]), [float(p)]
        elif abs(v - best_score) <= 1e-6:
            tie.append(float(p))
    if best_score <= 0 or not tie:
        return best_score, p0, best_origin
    # Several nearby periods fit equally well because each boundary may be
    # rounded to a different pixel; the middle of that plateau is the best
    # estimate of the true square size.
    p = float(np.mean(tie))
    hi = length + 1 - 8.0 * p
    origins = np.arange(0.0, hi + 1e-9, 0.5)
    vals = _comb_min(profile, p, origins, 1)
    i = int(np.argmax(vals))
    o = float(origins[i])
    lo2, hi2 = max(0.0, o - 0.6), min(hi, o + 0.6)
    if hi2 >= lo2:
        fine = np.arange(lo2, hi2 + 1e-9, 0.05)
        vals2 = _comb_min(profile, p, fine, 1)
        j = int(np.argmax(vals2))
        if vals2[j] >= vals[i] - 1e-6:
            o = float(fine[j])
    return best_score, p, o


def _lattice(origin: float, p: float, size: float, n: int) -> list:
    """All valid grid origins sharing the given phase (`origin + k*p`)."""
    k_lo = math.ceil((0.0 - origin) / p - 1e-9)
    k_hi = math.floor((n - size - origin) / p + 1e-9)
    if k_hi < k_lo:
        return []
    return [origin + k * p for k in range(k_lo, k_hi + 1)]


def _checker_scores(integral: np.ndarray, xs: np.ndarray, ys: np.ndarray,
                    sx: float, sy: float):
    """Alternating-colour contrast for every candidate origin pair.

    Samples the interior of the four empty middle ranks (rows 2-5) on the
    starting position: the true grid alternates light/dark cleanly, while a
    grid shifted one square pulls page background into one column and loses
    contrast. Vectorised over all lattice candidates with an integral image.
    """
    if xs.size == 0 or ys.size == 0:
        return None
    h, w = integral.shape[0] - 1, integral.shape[1] - 1
    cols = np.arange(8)
    rows = np.arange(2, 6)
    cx = xs[:, None] + (cols[None, :] + 0.5) * sx
    hx = 0.22 * sx
    x0 = np.clip(np.rint(cx - hx).astype(np.int32), 0, w)
    x1 = np.clip(np.rint(cx + hx).astype(np.int32), 0, w)
    cy = ys[:, None] + (rows[None, :] + 0.5) * sy
    hy = 0.22 * sy
    y0 = np.clip(np.rint(cy - hy).astype(np.int32), 0, h)
    y1 = np.clip(np.rint(cy + hy).astype(np.int32), 0, h)
    Y0, Y1 = y0[:, :, None, None], y1[:, :, None, None]
    X0, X1 = x0[None, None, :, :], x1[None, None, :, :]
    sums = integral[Y1, X1] - integral[Y0, X1] - integral[Y1, X0] + integral[Y0, X0]
    area = np.maximum((y1 - y0)[:, :, None, None] * (x1 - x0)[None, None, :, :], 1)
    means = sums / area
    even_parity = (((rows[:, None] + cols[None, :]) % 2) == 0)[None, :, None, :]
    even_vals = np.where(even_parity, means, 0.0)
    odd_vals = np.where(even_parity, 0.0, means)
    even_mean = even_vals.sum(axis=(1, 3)) / 16.0
    odd_mean = odd_vals.sum(axis=(1, 3)) / 16.0
    # Each colour class on an empty rank is a flat square tone; text lines or
    # photos that merely look periodic vary a lot from square to square.
    even_std = np.sqrt(np.where(even_parity, (means - even_mean[:, None, :, None]) ** 2,
                                0.0).sum(axis=(1, 3)) / 16.0)
    odd_std = np.sqrt(np.where(even_parity, 0.0,
                               (means - odd_mean[:, None, :, None]) ** 2).sum(axis=(1, 3)) / 16.0)
    contrast = np.abs(even_mean - odd_mean)
    valid = (contrast > _MIN_CHECKER) & (contrast >= 2.5 * np.maximum(even_std, odd_std))
    return np.where(valid, contrast, 0.0)


def _fit_boundaries(profile: np.ndarray, origin: float, p: float) -> tuple:
    """Least-squares fit of the seven boundary peaks near a candidate grid.

    Browsers round each square edge to a whole pixel, so the true boundaries
    jitter by up to a pixel around a perfect grid. Fitting the actual peak
    positions recovers the inner board origin and size to sub-pixel accuracy.
    """
    n = profile.size
    ks = np.arange(1, 8, dtype=np.float64)
    rad = max(2, int(round(min(p * 0.08, 5.0))))
    peaks = []
    for pos in origin + ks * p - 1.0:
        c = int(round(pos))
        lo, hi = max(0, c - rad), min(n - 1, c + rad)
        if hi < lo:
            return origin, p
        seg = profile[lo:hi + 1]
        peaks.append(float(lo + int(np.argmax(seg))))
    peaks_arr = np.array(peaks)
    A = np.column_stack([np.ones_like(ks), ks])
    coef, *_ = np.linalg.lstsq(A, peaks_arr, rcond=None)
    resid = peaks_arr - A @ coef
    keep = np.abs(resid) <= 1.2
    if keep.sum() >= 4:
        coef, *_ = np.linalg.lstsq(A[keep], peaks_arr[keep], rcond=None)
    a, b = float(coef[0]), float(coef[1])
    new_origin, new_p = a + 1.0, b
    if not (0.94 * p <= new_p <= 1.06 * p):
        return origin, p
    if abs(new_origin - origin) > 0.35 * p:
        return origin, p
    return new_origin, new_p


def fit_board_rect(image: np.ndarray) -> tuple:
    """Locate the inner 8x8 board inside a calibration crop.

    Returns `(x, y, w, h)` in image pixels. Trims board frames, outside
    coordinates and loose margins (even a busy page around the board). The
    square grid is found from long straight edges along both axes, restricted
    to grids whose middle ranks show a clean light/dark checkerboard.
    """
    h, w = image.shape[:2]
    if h < 32 or w < 32:
        return 0, 0, w, h
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = np.abs(np.diff(gray, axis=1)).mean(axis=0).astype(np.float64)
    gy = np.abs(np.diff(gray, axis=0)).mean(axis=1).astype(np.float64)
    p_hi = min(h, w) / 8.0
    smooth_x, smooth_y = _dilate_profile(gx), _dilate_profile(gy)
    # Coarse search: one shared square size for both axes, requiring all seven
    # boundaries to be present. Sparse page UI lines cannot satisfy that.
    best_score, p0 = -1.0, None
    for p in np.arange(_MIN_SQUARE, p_hi + 1e-9, 0.5):
        sx = _coarse_axis(smooth_x, gx.size, p)
        if sx <= 0:
            continue
        sy = _coarse_axis(smooth_y, gy.size, p)
        if sy <= 0:
            continue
        score = min(sx, sy)
        if score > best_score:
            best_score, p0 = score, float(p)
    if p0 is None or best_score <= 0.3:
        return 0, 0, w, h
    _, px, ox = _refine_axis(gx, p0)
    _, py, oy = _refine_axis(gy, p0)
    if px <= 0 or py <= 0:
        return 0, 0, w, h
    bw, bh = 8.0 * px, 8.0 * py
    xs = _lattice(ox, px, bw, w)
    ys = _lattice(oy, py, bh, h)
    if not xs or not ys:
        return 0, 0, w, h
    integral = cv2.integral(gray)
    scores = _checker_scores(integral, np.array(xs, dtype=np.float64),
                             np.array(ys, dtype=np.float64), px, py)
    if scores is None:
        return 0, 0, w, h
    j, i = np.unravel_index(int(np.argmax(scores)), scores.shape)
    if float(scores[j, i]) <= _MIN_CHECKER:
        return 0, 0, w, h
    x, y = float(xs[i]), float(ys[j])
    x2, px2 = _fit_boundaries(gx, x, px)
    y2, py2 = _fit_boundaries(gy, y, py)
    if 0.94 * px <= px2 <= 1.06 * px and abs(x2 - x) <= 0.35 * px:
        x, px = x2, px2
    if 0.94 * py <= py2 <= 1.06 * py and abs(y2 - y) <= 0.35 * py:
        y, py = y2, py2
    bw, bh = 8.0 * px, 8.0 * py
    if abs(bw - bh) > 0.08 * max(bw, bh):
        return 0, 0, w, h
    xi = int(round(min(max(0.0, x), max(0.0, w - bw))))
    yi = int(round(min(max(0.0, y), max(0.0, h - bh))))
    bwi = int(round(min(bw, w - xi)))
    bhi = int(round(min(bh, h - yi)))
    # Snap a clean full-frame match to the exact image rect.
    if abs(w - h) <= 3 and xi <= 2 and yi <= 2 and bwi >= w - 4 and bhi >= h - 4:
        return 0, 0, w, h
    return xi, yi, bwi, bhi


def detect_bottom_color(image: np.ndarray, board_rect=None,
                        min_diff: float = 20.0):
    """Which colour's pieces sit on the bottom two ranks of a starting board.

    Used to catch a mis-clicked orientation on the calibration screen. On the
    starting position rows 0-1 and rows 6-7 have the same mix of light/dark
    squares, so comparing their brightness isolates the pieces: white pieces
    are brighter than black pieces in normal piece sets. Returns chess.WHITE,
    chess.BLACK, or None when the image does not give a clear answer.
    """
    h, w = image.shape[:2]
    if board_rect is not None and len(board_rect) == 4:
        rx, ry, rw, rh = board_rect
        if max(rw, rh) <= 1.5:          # fractions of the image
            rx, ry, rw, rh = rx * w, ry * h, rw * w, rh * h
    else:
        rx, ry, rw, rh = fit_board_rect(image)
    if rw < 64 or rh < 64:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    sx, sy = rw / 8.0, rh / 8.0

    def band(rows) -> float:
        values = []
        for r in rows:
            for c in range(8):
                cx, cy = rx + (c + 0.5) * sx, ry + (r + 0.5) * sy
                x0, x1 = int(round(cx - sx * 0.25)), int(round(cx + sx * 0.25))
                y0, y1 = int(round(cy - sy * 0.25)), int(round(cy + sy * 0.25))
                x0, y0 = max(0, x0), max(0, y0)
                x1, y1 = min(w, x1), min(h, y1)
                if x1 > x0 and y1 > y0:
                    values.append(float(gray[y0:y1, x0:x1].mean()))
        return float(np.mean(values)) if values else 0.0

    diff = band((6, 7)) - band((0, 1))
    if diff > min_diff:
        return chess.WHITE
    if diff < -min_diff:
        return chess.BLACK
    return None


def _foreground_fraction(crop: np.ndarray) -> float:
    """Share of the square that differs strongly from its background tint."""
    if crop is None or crop.size == 0:
        return 0.0
    h, w = crop.shape[:2]
    b = max(2, int(min(h, w) * 0.08))
    if h <= 2 * b + 1 or w <= 2 * b + 1:
        return 0.0
    f = crop.astype(np.float32)
    ring = np.concatenate([f[:b].reshape(-1, 3), f[-b:].reshape(-1, 3),
                           f[:, :b].reshape(-1, 3), f[:, -b:].reshape(-1, 3)])
    bg = np.median(ring, axis=0)
    mask = np.abs(f - bg).sum(axis=2) > 55.0
    inner = mask[b:h - b, b:w - b]
    return float(inner.mean()) if inner.size else 0.0


class Recognizer:
    def __init__(self, geometry: Geometry, flipped: bool = False, dpr: float = 1.0):
        self.geometry = geometry           # capture coordinates (physical pixels)
        self.flipped = flipped
        self.dpr = float(dpr)              # Qt logical -> physical scale
        self.templates: dict = {}          # (piece_type, color) -> np.ndarray
        self.learned = False
        # Inner board grid as fractions of the captured image: (x, y, w, h).
        self.board_rect: tuple = (0.0, 0.0, 1.0, 1.0)
        self.empty_limit: float = 0.035
        # Optional explicit Qt logical board rect (set when DPI/monitor offsets
        # make the simple /dpr mapping wrong).
        self.display: Geometry | None = None

    # ---- geometry -------------------------------------------------------
    def board_geometry(self) -> Geometry:
        """Inner board rectangle in physical screen pixels."""
        g = self.geometry
        fx, fy, fw, fh = self.board_rect
        return Geometry(int(round(g.x + fx * g.w)), int(round(g.y + fy * g.h)),
                        int(round(fw * g.w)), int(round(fh * g.h)))

    def display_geometry(self) -> Geometry:
        """Board rectangle in Qt logical pixels (for the on-screen overlay)."""
        if self.display is not None:
            d = self.display
            return Geometry(d.x, d.y, d.w, d.h)
        b = self.board_geometry()
        s = self.dpr or 1.0
        return Geometry(int(round(b.x / s)), int(round(b.y / s)),
                        int(round(b.w / s)), int(round(b.h / s)))

    def rescaled(self, dpr: float) -> Geometry:
        """The same logical board rectangle at a different display scale."""
        old = self.dpr or 1.0
        factor = float(dpr) / old
        if abs(factor - 1.0) < 1e-6:
            return self.geometry
        return Geometry(int(round(self.geometry.x * factor)),
                        int(round(self.geometry.y * factor)),
                        int(round(self.geometry.w * factor)),
                        int(round(self.geometry.h * factor)))

    # ---- learning -------------------------------------------------------
    def learn_from_start(self, image: np.ndarray,
                         board_rect: tuple | None = None) -> None:
        """Learn every piece template from an image of the initial position."""
        h, w = image.shape[:2]
        if board_rect is not None and len(board_rect) == 4:
            bx, by, bw, bh = board_rect
        else:
            bx, by, bw, bh = fit_board_rect(image)
        self.board_rect = (bx / w, by / h, bw / w, bh / h)

        board = chess.Board()
        vectors: dict = {}
        for sq in chess.SQUARES:
            piece = board.piece_at(sq)
            if piece is None:
                continue
            row, col = _screen_row_col(sq, self.flipped)
            vec = self._cell_image(image, row, col, TEMPLATE_FRAC, T)
            vectors.setdefault((piece.piece_type, piece.color), []).append(vec)
        self.templates = {}
        for key, vecs in vectors.items():
            self.templates[key] = np.mean(vecs, axis=0).astype(np.float32)

        # Measure how much residual "texture" an empty calibration square has,
        # so patterned boards are not mistaken for noise-filled squares later.
        # Only squares that are empty in the starting position are sampled:
        # including piece squares would inflate the limit and make real pieces
        # look like noise.
        energies = []
        for sq in chess.SQUARES:
            if board.piece_at(sq) is not None:
                continue
            row, col = _screen_row_col(sq, self.flipped)
            vec = self._cell_image(image, row, col, TEMPLATE_FRAC, T)
            if vec is None:
                continue
            # Same 0..1 scale that classify_cells() compares against.
            vec = vec.astype(np.float32) / 255.0
            vec = vec - vec.reshape(-1, 3).mean(axis=0)
            energies.append(float(np.sqrt((vec ** 2).mean())))
        if energies:
            noise = float(np.percentile(energies, 95))
            self.empty_limit = float(np.clip(noise * EMPTY_MARGIN + 0.008,
                                             0.03, 0.20))
        else:
            self.empty_limit = 0.035
        self.learned = True

    # ---- classification -------------------------------------------------
    def _cell_image(self, image: np.ndarray, row: int, col: int, frac: float,
                    size: int | None) -> np.ndarray | None:
        """Crop a cell of the fitted grid; optionally resize it to `size`."""
        h, w = image.shape[:2]
        fx, fy, fw, fh = self.board_rect
        bx, by = fx * w, fy * h
        step_x, step_y = fw * w / 8.0, fh * h / 8.0
        cx = bx + (col + 0.5) * step_x
        cy = by + (row + 0.5) * step_y
        half_x, half_y = step_x * frac / 2.0, step_y * frac / 2.0
        x0 = max(0, int(round(cx - half_x)))
        x1 = min(w, int(round(cx + half_x)))
        y0 = max(0, int(round(cy - half_y)))
        y1 = min(h, int(round(cy + half_y)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        crop = image[y0:y1, x0:x1]
        if size is None:
            return crop
        return cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA)

    def _search_patch(self, crop: np.ndarray) -> np.ndarray:
        """Resize a full cell so a TEMPLATE_FRAC template can slide inside it."""
        side = int(round(T / TEMPLATE_FRAC))
        patch = cv2.resize(crop, (side, side), interpolation=cv2.INTER_AREA)
        return patch.astype(np.float32) / 255.0

    def classify_cells(self, image: np.ndarray) -> dict:
        """Classify each physical screen cell: {(row, col): value}."""
        if not self.learned:
            raise RuntimeError("call learn_from_start() first")
        keys = list(self.templates.keys())
        templates = [self.templates[k] for k in keys]
        out = {}
        for row in range(8):
            for col in range(8):
                crop = self._cell_image(image, row, col, 1.0, None)
                if crop is None:
                    out[(row, col)] = OBS_UNKNOWN
                    continue
                # Empty squares, legal-move dots, coordinate labels and flat
                # selection/highlight tints are rejected cheaply from a
                # foreground-coverage check.
                fg = _foreground_fraction(crop)
                if fg < DOT_MAX:
                    out[(row, col)] = None
                    continue
                v = self._search_patch(crop)
                best_corr, best_key = -2.0, None
                for key, template in zip(keys, templates):
                    res = cv2.matchTemplate(v, template, cv2.TM_CCOEFF_NORMED)
                    corr = float(res.max())
                    if corr > best_corr:
                        best_corr, best_key = corr, key
                if best_corr >= PIECE_CORR and best_key is not None:
                    out[(row, col)] = chess.Piece(best_key[0], best_key[1])
                    continue
                # Not a piece: decide between a textured empty square and an
                # unreadable blob (noise, cursor, animation smear).
                vec = cv2.resize(crop, (T, T),
                                 interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
                vec = vec - vec.reshape(-1, 3).mean(axis=0)
                energy = float(np.sqrt((vec ** 2).mean()))
                out[(row, col)] = None if energy <= self.empty_limit else OBS_UNKNOWN
        return out

    @staticmethod
    def observed_from_cells(cells: dict, flipped: bool) -> dict:
        """Map physical screen cells to logical chess squares."""
        out = {}
        for (row, col), value in cells.items():
            file = 7 - col if flipped else col
            rank = row if flipped else 7 - row
            out[chess.square(file, rank)] = value
        return out

    def classify_image(self, image: np.ndarray, flipped: bool = None) -> dict:
        """image = board-only crop. Returns {square: Piece | None | OBS_UNKNOWN}.

        `flipped` overrides the stored orientation for this frame (used to
        detect that the board was flipped while playing)."""
        if not self.learned:
            raise RuntimeError("call learn_from_start() first")
        flipped = self.flipped if flipped is None else flipped
        cells = self.classify_cells(image)
        return self.observed_from_cells(cells, flipped)

    def capture(self) -> np.ndarray:
        g = self.geometry
        return grab_screen(g.x, g.y, g.w, g.h)

    def classify(self) -> dict:
        return self.classify_image(self.capture())

    # ---- persistence ----------------------------------------------------
    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        arrays = {f"{k[0]}_{k[1]}": v for k, v in self.templates.items()}
        np.savez_compressed(path + ".npz", **arrays)
        meta = {"geometry": self.geometry.to_dict(), "flipped": self.flipped,
                "dpr": self.dpr, "board_rect": list(self.board_rect),
                "empty_limit": self.empty_limit}
        if self.display is not None:
            meta["display"] = self.display.to_dict()
        with open(path + ".json", "w", encoding="utf-8") as fh:
            json.dump(meta, fh, indent=2)

    @classmethod
    def load(cls, path: str):
        with open(path + ".json", encoding="utf-8") as fh:
            meta = json.load(fh)
        rec = cls(Geometry.from_dict(meta["geometry"]), bool(meta["flipped"]),
                  float(meta.get("dpr", 1.0)))
        rec.board_rect = tuple(meta.get("board_rect", (0.0, 0.0, 1.0, 1.0)))
        rec.empty_limit = float(meta.get("empty_limit", 0.035))
        if meta.get("display"):
            rec.display = Geometry.from_dict(meta["display"])
        data = np.load(path + ".npz")
        rec.templates = {(int(k.split("_")[0]), k.split("_")[1] == "True"):
                         data[k].astype(np.float32) for k in data.files}
        rec.learned = bool(rec.templates)
        return rec
