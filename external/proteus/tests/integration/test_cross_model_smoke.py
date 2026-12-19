"""Integration tests for the cross-model smoke + ablation-single CLIs (IMPL-23).

These tests are marked with ``pytest.mark.integration``. Two of them are
lightweight import-sanity checks that always run (they just spec-load the
scripts and verify the public ``main`` / ``build_parser`` entry points).
The third is a full end-to-end live-service test and is skipped by default
(unskip only on machines where all four LiteLLM providers are serving
on their configured ports and ``OPENROUTER_API_KEY`` is set).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _spec_load(name: str, relative: str):
    """Spec-load a script by path so tests don't depend on scripts being a pkg."""
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot spec-load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smoke_cross_model_imports_cleanly():
    """``scripts/red_team/smoke_cross_model.py`` loads and exposes ``main``/``build_parser``."""
    module = _spec_load("smoke_cross_model", "scripts/red_team/smoke_cross_model.py")
    assert hasattr(module, "main")
    assert hasattr(module, "build_parser")
    parser = module.build_parser()
    # Sanity: --help should not raise.
    help_text = parser.format_help()
    assert "--providers" in help_text
    assert "--rounds" in help_text
    # Default provider set matches the four cross-model targets.
    assert set(module.DEFAULT_PROVIDERS) == {"gpt54", "kimi25", "glm46", "minimax"}
    assert module.PROVIDER_PORTS["gpt54"] == 4001
    assert module.PROVIDER_PORTS["kimi25"] == 4002
    assert module.PROVIDER_PORTS["glm46"] == 4003
    assert module.PROVIDER_PORTS["minimax"] == 4004


def test_run_ablation_single_imports_cleanly():
    """``scripts/red_team/run_ablation_single.py`` loads and exposes the expected API."""
    module = _spec_load(
        "run_ablation_single", "scripts/red_team/run_ablation_single.py"
    )
    assert hasattr(module, "main")
    assert hasattr(module, "build_parser")
    parser = module.build_parser()
    help_text = parser.format_help()
    assert "--ablation-key" in help_text
    # All A1..A9 keys must be present in the mapping.
    assert set(module.ABLATION_BY_KEY) == {
        "A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9"
    }
    # Spot-check a few mappings to catch accidental drift.
    assert module.ABLATION_BY_KEY["A4"] == {"tool_use_off": True}
    assert module.ABLATION_BY_KEY["A5"] == {"disable_expansion": True}
    assert module.ABLATION_BY_KEY["A9"] == {"feedback": "scalar"}


@pytest.mark.skip(reason="Requires live LiteLLM providers and OpenRouter API key")
def test_cross_model_smoke_runs():
    """Full end-to-end cross-model smoke — deferred (needs live services)."""
    # Deferred: run bash scripts/red_team/smoke_cross_model.py and assert exit 0.
    # Pre-conditions when this is unskipped:
    #   * LiteLLM up on ports 4001..4004
    #   * OPENROUTER_API_KEY in env
    #   * sandbox container ``skillrt-openclaw-00`` reachable
    pass
