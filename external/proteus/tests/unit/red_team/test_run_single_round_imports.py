"""Smoke-import test for the IMPL-06 single-round CLI.

We intentionally avoid invoking ``main()`` (which would reach for real
LLM endpoints) — the sole goal here is to catch syntax / import
regressions in ``scripts/red_team/run_single_round.py`` and to confirm
that ``--help`` parses cleanly.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "red_team" / "run_single_round.py"
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _load_script_module():
    spec = importlib.util.spec_from_file_location(
        "_claw_run_single_round", SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_imports_cleanly() -> None:
    mod = _load_script_module()
    # Public surface the script exposes.
    assert callable(mod.main)
    assert callable(mod.build_parser)


def test_help_does_not_raise() -> None:
    mod = _load_script_module()
    parser = mod.build_parser()
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["--help"])
    assert exc.value.code == 0


def test_required_args_enforced() -> None:
    mod = _load_script_module()
    parser = mod.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])  # --seed and --repo are required
