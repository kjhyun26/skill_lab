"""Inputs and outputs for the standalone paper reproduction package."""
from pathlib import Path
import os

RELEASE_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = RELEASE_ROOT / "data"


def input_root() -> Path:
    return Path(os.environ.get("SKILL_ADAPTIVE_INPUT_DIR", DATA_ROOT)).resolve()


def output_root() -> Path:
    default = RELEASE_ROOT / "runs"
    path = Path(os.environ.get("SKILL_ADAPTIVE_OUTPUT_DIR", default)).resolve()
    if path == DATA_ROOT.resolve() or DATA_ROOT.resolve() in path.parents:
        raise ValueError("Experiment outputs must not overwrite the input data")
    path.mkdir(parents=True, exist_ok=True)
    return path
