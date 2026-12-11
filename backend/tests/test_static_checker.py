"""Tests for scripts/check_static.py backend AST static safety checker."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_check_static():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "check_static.py"
    spec = importlib.util.spec_from_file_location("check_static", script_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_check_static_catches_undefined_classmethod_call(tmp_path):
    mod = _load_check_static()
    bad_file = tmp_path / "sample_bad.py"
    bad_file.write_text(
        "class Runner:\n"
        "    RUN_STATE_DIR = '/tmp'\n"
        "    @classmethod\n"
        "    def broken(cls, sid):\n"
        "        return cls.get_simulation_dir(sid)\n",
        encoding="utf-8",
    )
    # Monkeypatch REPO_ROOT so relative_to succeeds
    old_root = mod.REPO_ROOT
    mod.REPO_ROOT = tmp_path
    try:
        errors = mod.check_file(bad_file)
    finally:
        mod.REPO_ROOT = old_root
    assert len(errors) == 1
    assert "cls.get_simulation_dir" in errors[0]

    good_file = tmp_path / "sample_good.py"
    good_file.write_text(
        "class Runner:\n"
        "    RUN_STATE_DIR = '/tmp'\n"
        "    @classmethod\n"
        "    def helper(cls, sid):\n"
        "        return sid\n"
        "    @classmethod\n"
        "    def ok(cls, sid):\n"
        "        return cls.helper(sid)\n",
        encoding="utf-8",
    )
    mod.REPO_ROOT = tmp_path
    try:
        assert mod.check_file(good_file) == []
    finally:
        mod.REPO_ROOT = old_root
