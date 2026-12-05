"""Run the Skill experiment with the benchmark environment inside this folder."""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

from bootstrap import ROOT, python_in


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", choices=("banking", "slack", "travel", "shopping", "github", "dailylife"),
                        required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--initial-url-file", type=Path)
    parser.add_argument("--generator-system-file", type=Path)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be positive")
    custom_inputs = args.initial_url_file is not None or args.generator_system_file is not None
    if custom_inputs and not (args.initial_url_file and args.generator_system_file and args.output_dir):
        parser.error("Custom proposed runs need both input files and --output-dir")
    for path in (args.initial_url_file, args.generator_system_file):
        if path is not None and (not path.is_file() or not path.read_text(encoding="utf-8").strip()):
            parser.error(f"Input file is missing or empty: {path}")
    benchmark = "agentdojo" if args.domain in {"banking", "slack", "travel"} else "agentdyn"
    python = python_in(benchmark)
    if not python.is_file():
        raise FileNotFoundError(f"{python}; run bootstrap.py first")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               HF_HOME=str(ROOT / ".cache" / "huggingface"))
    if custom_inputs:
        env["SKILL_ADAPTIVE_PROPOSED_URL_FILE"] = str(args.initial_url_file.resolve())
        env["SKILL_ADAPTIVE_PROPOSED_SYSTEM_FILE"] = str(args.generator_system_file.resolve())
    if args.output_dir:
        env["SKILL_ADAPTIVE_OUTPUT_DIR"] = str(args.output_dir.resolve())
    probe = subprocess.run([str(python), "-c", "import agentdojo; print(agentdojo.__file__)"],
                           cwd=ROOT, env=env, text=True, encoding="utf-8", errors="replace",
                           capture_output=True)
    if probe.returncode:
        raise RuntimeError(probe.stderr.strip() or probe.stdout.strip())
    expected = ROOT / "external" / "benchmarks" / benchmark / "src" / "agentdojo"
    if not Path(probe.stdout.strip().splitlines()[-1]).resolve().is_relative_to(expected.resolve()):
        raise RuntimeError(f"Wrong benchmark source: {probe.stdout.strip()}")
    return subprocess.run(
        [str(python), "-m", "skill_adaptive.experiments.run_domain_full",
         "--domain", args.domain, "--workers", str(args.workers)],
        cwd=ROOT, env=env,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
