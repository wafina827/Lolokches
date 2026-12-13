"""Screen capture + square recognition.

Templates are *learned* from your own board: you show the starting position,
the tool stores a normalised (mean-subtracted) image of each piece type, then
classifies every square by nearest-template distance. Mean subtraction makes
it insensitive to light/dark squares, last-move highlights and selection tints,
which is what lets it work with any site's piece theme.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass

import chess
import cv2
import numpy as np

from .capture import grab_screen
from .tracker import OBS_UNKNOWN

T = 32          # template size in pixels
MARGIN = 0.12   # ignore border of each square (coordinates/grid lines)
EMPTY_ENERGY = 0.035   # RMS contrast below this => empty square
UNKNOWN_DIST = 0.95    # best template distance above this => give up on square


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


def _vector(patch_bgr: np.ndarray) -> np.ndarray:
    """Square patch -> zero-mean, unit-scale RGB vector; background/highlights drop out."""
    img = cv2.resize(patch_bgr, (T, T), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    img -= img.reshape(-1, 3).mean(axis=0)
    return img.reshape(-1)


def _square_patch(image: np.ndarray, geom: Geometry, file: int, rank: int,
                  flipped: bool) -> np.ndarray:
    h, w = image.shape[:2]
    sx, sy = w / 8.0, h / 8.0
    col = 7 - file if flipped else file
    row = rank if flipped else 7 - rank
    x0 = int(round((col + MARGIN) * sx))
    x1 = int(round((col + 1 - MARGIN) * sx))
    y0 = int(round((row + MARGIN) * sy))
    y1 = int(round((row + 1 - MARGIN) * sy))
    x0, x1 = max(0, x0), min(w, max(x0 + 2, x1))
    y0, y1 = max(0, y0), min(h, max(y0 + 2, y1))
    return image[y0:y1, x0:x1]


class Recognizer:
    def __init__(self, geometry: Geometry, flipped: bool = False, dpr: float = 1.0):
        self.geometry = geometry           # capture coordinates (physical pixels)
        self.flipped = flipped
        self.dpr = float(dpr)              # Qt logical -> physical scale
        self.templates: dict = {}      # (piece_type, color) -> np.ndarray
        self.learned = False

    def display_geometry(self) -> Geometry:
        """Board rectangle in Qt logical pixels (for the on-screen overlay)."""
        d = self.dpr or 1.0
        return Geometry(int(round(self.geometry.x / d)), int(round(self.geometry.y / d)),
                        int(round(self.geometry.w / d)), int(round(self.geometry.h / d)))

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
    def learn_from_start(self, image: np.ndarray) -> None:
        """Learn every piece template from an image of the initial position."""
        board = chess.Board()
        vectors: dict = {}
        for sq in chess.SQUARES:
            piece = board.piece_at(sq)
            if piece is None:
                continue
            vec = _vector(_square_patch(image, self.geometry, chess.square_file(sq),
                                        chess.square_rank(sq), self.flipped))
            vectors.setdefault((piece.piece_type, piece.color), []).append(vec)
        self.templates = {}
        for key, vecs in vectors.items():
            mean = np.mean(vecs, axis=0)
            self.templates[key] = mean
        self.learned = True

    # ---- classification -------------------------------------------------
    def classify_image(self, image: np.ndarray, flipped: bool = None) -> dict:
        """image = board-only crop. Returns {square: Piece | None | OBS_UNKNOWN}.

        `flipped` overrides the stored orientation for this frame (used to
        detect that the board was flipped while playing)."""
        if not self.learned:
            raise RuntimeError("call learn_from_start() first")
        flipped = self.flipped if flipped is None else flipped
        keys = list(self.templates.keys())
        mat = np.stack([self.templates[k] for k in keys])
        mat_norm = np.linalg.norm(mat, axis=1) + 1e-9
        out = {}
        for sq in chess.SQUARES:
            vec = _vector(_square_patch(image, self.geometry, chess.square_file(sq),
                                        chess.square_rank(sq), flipped))
            energy = float(np.linalg.norm(vec) / np.sqrt(vec.size))
            if energy < EMPTY_ENERGY:
                out[sq] = None
                continue
            # cosine distance to each piece template
            sims = (mat @ vec) / (mat_norm * (np.linalg.norm(vec) + 1e-9))
            best = int(np.argmax(sims))
            dist = 1.0 - float(sims[best])
            if dist > UNKNOWN_DIST:
                out[sq] = OBS_UNKNOWN
            else:
                piece_type, color = keys[best]
                out[sq] = chess.Piece(piece_type, color)
        return out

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
        with open(path + ".json", "w", encoding="utf-8") as fh:
            json.dump({"geometry": self.geometry.to_dict(), "flipped": self.flipped,
                       "dpr": self.dpr}, fh, indent=2)

    @classmethod
    def load(cls, path: str):
        with open(path + ".json", encoding="utf-8") as fh:
            meta = json.load(fh)
        rec = cls(Geometry.from_dict(meta["geometry"]), bool(meta["flipped"]),
                  float(meta.get("dpr", 1.0)))
        data = np.load(path + ".npz")
        rec.templates = {(int(k.split("_")[0]), k.split("_")[1] == "True"): data[k]
                         for k in data.files}
        rec.learned = bool(rec.templates)
        return rec
