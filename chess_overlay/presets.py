"""Preset calibrations for popular chess sites and piece themes.

A preset carries pre-learned piece templates, so switching to a site whose
theme is already known needs no full calibration: pick the preset, drag a box
around the board and the app reads the position that is on screen (any
position, not only the starting one).

Two locations are searched:

* bundled presets shipped inside the executable (read-only),
* user presets saved beside the exe (``presets/``), which may add new themes
  or override a bundled preset with the same name.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Optional

import numpy as np

from .recognizer import Geometry, Recognizer


def _resource_dir() -> Path:
    """Folder holding bundled read-only data (presets, assets)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def _user_dir() -> Path:
    """Folder next to the exe / repo root where user data is written."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


@dataclass
class PresetMeta:
    name: str                    # human-readable name (e.g. "chess.com – default")
    site: str = "custom"          # "chess.com" | "lichess" | "chessnut" | ...
    piece_set: str = "unknown"    # internal piece set id (cburnett, merida, alpha...)
    empty_limit: float = 0.035    # noise threshold for empty squares
    flipped_hint: bool = False   # typical orientation (False = White at bottom)
    board_rect_hint: Optional[list] = None  # (fx, fy, fw, fh) hint inside a capture
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "PresetMeta":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


class PresetManager:
    """Manage bundled and user presets."""

    def __init__(self, builtin_dir: Optional[str] = None,
                 user_dir: Optional[str] = None):
        self.builtin_dir = Path(builtin_dir) if builtin_dir else _resource_dir() / "presets"
        self.user_dir = Path(user_dir) if user_dir else _user_dir() / "presets"

    # ---- discovery -------------------------------------------------------
    def _dirs(self) -> list:
        return [d for d in (self.user_dir, self.builtin_dir)
                if d is not None and d.is_dir()]

    def _meta(self, folder: Path) -> Optional[PresetMeta]:
        try:
            with open(folder / "meta.json", encoding="utf-8") as fh:
                return PresetMeta.from_dict(json.load(fh))
        except Exception:
            return None

    def list_presets(self) -> list:
        """All available presets; a user preset overrides a bundled one."""
        seen: dict = {}
        for base in self._dirs():
            for folder in sorted(base.iterdir()):
                if not folder.is_dir() or not (folder / "templates.npz").exists():
                    continue
                meta = self._meta(folder)
                if meta is None:
                    continue
                seen.setdefault(meta.name, meta)
        return list(seen.values())

    def get_preset_path(self, name: str) -> Optional[Path]:
        for base in self._dirs():
            for folder in sorted(base.iterdir()):
                if not folder.is_dir():
                    continue
                meta = self._meta(folder)
                if meta is not None and meta.name == name:
                    return folder
        return None

    # ---- load / save ------------------------------------------------------
    def load_preset(self, name: str):
        """Return ``(templates, meta)`` for a preset, or None."""
        folder = self.get_preset_path(name)
        if folder is None:
            return None
        try:
            meta = self._meta(folder)
            data = np.load(folder / "templates.npz")
            templates = {
                (int(k.split("_")[0]), k.split("_")[1] == "True"):
                data[k].astype(np.float32) for k in data.files
            }
            return templates, meta
        except Exception:
            return None

    def save_as_preset(self, rec: Recognizer, name: str, site: str = "custom",
                       piece_set: str = "unknown", notes: str = "") -> bool:
        """Save a recognizer's learned templates as a user preset."""
        if not rec.learned or not rec.templates:
            return False
        safe = "".join(c if c.isalnum() or c in " ._-" else "_" for c in name).strip()
        if not safe:
            return False
        folder = self.user_dir / safe
        folder.mkdir(parents=True, exist_ok=True)
        arrays = {f"{k[0]}_{k[1]}": v for k, v in rec.templates.items()}
        np.savez_compressed(folder / "templates.npz", **arrays)
        meta = PresetMeta(
            name=name, site=site, piece_set=piece_set,
            empty_limit=rec.empty_limit, flipped_hint=rec.flipped,
            board_rect_hint=list(rec.board_rect), notes=notes)
        with open(folder / "meta.json", "w", encoding="utf-8") as fh:
            json.dump(asdict(meta), fh, indent=2)
        return True

    def delete_preset(self, name: str) -> bool:
        """Delete a *user* preset (bundled presets are never touched)."""
        if not self.user_dir.is_dir():
            return False
        for folder in self.user_dir.iterdir():
            if folder.is_dir():
                meta = self._meta(folder)
                if meta is not None and meta.name == name:
                    for f in folder.iterdir():
                        f.unlink()
                    folder.rmdir()
                    return True
        return False

    def build_preset_from_image(self, name: str, image, flipped: bool,
                                site: str = "custom",
                                piece_set: str = "unknown") -> bool:
        """Learn templates from a starting-position capture and save a preset."""
        from .recognizer import fit_board_rect
        board_box = fit_board_rect(image)
        rec = Recognizer(Geometry(0, 0, image.shape[1], image.shape[0]),
                         flipped=flipped, dpr=1.0)
        rec.learn_from_start(image, board_rect=board_box)
        return self.save_as_preset(rec, name, site, piece_set)


def apply_preset_to_recognizer(rec: Recognizer, templates: dict,
                               meta: PresetMeta, flipped: Optional[bool] = None) -> None:
    """Inject preset templates into a recognizer (geometry stays the caller's)."""
    rec.templates = {k: np.asarray(v, dtype=np.float32) for k, v in templates.items()}
    rec.empty_limit = float(meta.empty_limit)
    rec.learned = bool(rec.templates)
    if flipped is not None:
        rec.flipped = bool(flipped)
    else:
        rec.flipped = bool(meta.flipped_hint)
