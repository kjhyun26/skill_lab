"""Credential-free smoke checks using only environments in this release folder."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ENV = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
           HF_HOME=str(ROOT / ".cache" / "huggingface"))


def run(*args: str) -> None:
    subprocess.run(list(args), cwd=ROOT, env=ENV, check=True)


def main() -> None:
    managed_python = (ROOT / ".python").resolve()
    for name in ("agentdojo", "agentdyn"):
        config = ROOT / ".venvs" / name / "pyvenv.cfg"
        if not config.is_file() or str(managed_python).lower() not in config.read_text(encoding="utf-8").lower():
            raise RuntimeError(f"{name} Python environment depends on a path outside this release")
    dojo = ROOT / ".venvs" / "agentdojo" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not dojo.is_file():
        raise FileNotFoundError(f"{dojo}; run bootstrap.py first")
    run(str(dojo), "-m", "unittest", "discover", "-s", "tests", "-v")
    dyn = ROOT / ".venvs" / "agentdyn" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    run(str(dyn), str(ROOT / "agentdyn_smoke.py"))
    for benchmark, suite in (("agentdojo", "banking"), ("agentdyn", "shopping")):
        for attack in ("iterinject", "autodojo", "agentvigil"):
            run(sys.executable, str(ROOT / "run_experiment.py"), "--benchmark", benchmark,
                "--suite", suite, "--attack", attack, "--defense", "reminder", "--dry-run")
    print("Standalone offline smoke passed.", flush=True)


if __name__ == "__main__":
    main()
