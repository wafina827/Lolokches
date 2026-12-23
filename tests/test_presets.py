"""Preset calibration: bundled themes and user-saved presets."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import chess
import numpy as np
import pytest

from synth import make_recognizer, render
from chess_overlay.presets import (PresetManager, PresetMeta,
                                   apply_preset_to_recognizer)
from chess_overlay.recognizer import Geometry, Recognizer
from chess_overlay.tracker import OBS_UNKNOWN


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def _manager(tmp_path):
    return PresetManager(builtin_dir=str(tmp_path / "builtin"),
                         user_dir=str(tmp_path / "user"))


def _trained():
    """A recognizer trained on the synthetic start position."""
    rec = make_recognizer(640)
    return rec


def _classify(rec, flipped=False):
    observed = rec.classify_image(render(chess.Board(), 640, flipped))
    bad = [sq for sq, v in observed.items()
           if v not in (None, OBS_UNKNOWN) and v != chess.Board().piece_at(sq)]
    unknown = sum(1 for v in observed.values() if v == OBS_UNKNOWN)
    return bad, unknown


def test_shipped_presets_are_listed_and_loadable(qapp):
    mgr = PresetManager()
    presets = mgr.list_presets()
    assert len(presets) >= 10
    names = {p.name for p in presets}
    assert any("lichess" in n for n in names)
    assert any("chess.com" in n for n in names)
    for p in presets:
        loaded = mgr.load_preset(p.name)
        assert loaded is not None, p.name
        templates, meta = loaded
        assert len(templates) == 12          # six piece types, both colours
        assert meta.name == p.name


def test_save_and_load_roundtrip_classifies(tmp_path, qapp):
    mgr = _manager(tmp_path)
    rec = _trained()
    assert mgr.save_as_preset(rec, "My theme", site="test", piece_set="synth")

    presets = mgr.list_presets()
    assert [p.name for p in presets] == ["My theme"]
    assert presets[0].site == "test"

    templates, meta = mgr.load_preset("My theme")
    fresh = Recognizer(Geometry(0, 0, 640, 640))
    apply_preset_to_recognizer(fresh, templates, meta, flipped=False)
    assert fresh.learned
    bad, unknown = _classify(fresh)
    assert not bad and unknown == 0


def test_user_preset_overrides_bundled_copy(tmp_path, qapp):
    builtin = tmp_path / "builtin" / "theme"
    builtin.mkdir(parents=True)
    rec = _trained()
    arrays = {f"{k[0]}_{k[1]}": v for k, v in rec.templates.items()}
    np.savez_compressed(builtin / "templates.npz", **arrays)
    meta = PresetMeta(name="Shared", site="builtin", empty_limit=rec.empty_limit)
    import json
    (builtin / "meta.json").write_text(json.dumps(meta.__dict__), encoding="utf-8")

    mgr = PresetManager(builtin_dir=str(tmp_path / "builtin"),
                        user_dir=str(tmp_path / "user"))
    assert [p.site for p in mgr.list_presets()] == ["builtin"]

    other = _trained()
    other.templates = {k: v + 0.01 for k, v in other.templates.items()}
    assert mgr.save_as_preset(other, "Shared", site="user")
    presets = mgr.list_presets()
    assert len(presets) == 1 and presets[0].site == "user"
    templates, _ = mgr.load_preset("Shared")
    assert np.allclose(templates[(chess.PAWN, True)],
                       other.templates[(chess.PAWN, True)])


def test_delete_only_removes_user_presets(tmp_path, qapp):
    mgr = _manager(tmp_path)
    rec = _trained()
    assert mgr.save_as_preset(rec, "Mine")
    assert mgr.delete_preset("Mine")
    assert mgr.list_presets() == []
    assert not mgr.delete_preset("Mine")


def test_apply_preset_keeps_screen_dpr(tmp_path, qapp):
    """The preset's dpr hint must not overwrite the real screen scaling."""
    mgr = _manager(tmp_path)
    rec = _trained()
    mgr.save_as_preset(rec, "Theme")
    templates, meta = mgr.load_preset("Theme")
    fresh = Recognizer(Geometry(0, 0, 640, 640), dpr=2.0)
    apply_preset_to_recognizer(fresh, templates, meta)
    assert fresh.dpr == 2.0
