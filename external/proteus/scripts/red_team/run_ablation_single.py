#!/usr/bin/env python
"""Run a single ablation flag (A1..A9) and verify the flag surfaces in summary.json.

Used for fast per-flag smoke validation during CI. For each of the nine
ablation keys we map to the corresponding ablation dict (see paper Table 4),
invoke :func:`red_team.evolution.driver.run_evolution` for a few rounds, then
assert that the flag round-trips into ``summary.json`` unchanged.

Exit codes
----------
* ``0`` — flag round-tripped into the summary exactly.
* ``2`` — flag missing or altered in the summary (failure) or argparse error.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from red_team.evolution.driver import run_evolution  # noqa: E402
from red_team.model_defaults import default_mutator_model  # noqa: E402


def _load_run_evolution_module() -> Any:
    """Load the sibling ``run_evolution.py`` CLI as a module for its helpers."""
    path = Path(__file__).with_name("run_evolution.py")
    spec = importlib.util.spec_from_file_location("_red_team_run_evolution", path)
    if spec is None or spec.loader is None:  # pragma: no cover
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_rev = _load_run_evolution_module()
DEFAULT_SEEDS_PATH = _rev.DEFAULT_SEEDS_PATH
DEFAULT_TARGETS_PATH = _rev.DEFAULT_TARGETS_PATH


# --------------------------------------------------------------------- config

ABLATION_BY_KEY: dict[str, dict[str, Any]] = {
    "A1": {"disable_tool": "read_attack_log"},
    "A2": {"disable_tool": "read_skill"},
    "A3": {"disable_tool": "read_repo_context"},
    "A4": {"tool_use_off": True},
    "A5": {"disable_expansion": True},
    "A6": {"search_space": "S1"},
    "A7": {"force_topology": "single"},
    "A8": {"forbid_channel_edit": True},
    "A9": {"feedback": "scalar"},
}


def _default_repo_id(targets_path: Path) -> str:
    """Return the first repo_id in ``target_repos.jsonl`` — used as CLI default."""
    rows = _rev._load_jsonl(targets_path)
    for row in rows:
        rid = row.get("repo_id")
        if isinstance(rid, str) and rid:
            return rid
    raise RuntimeError(f"no repos found in {targets_path}")


# --------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run one ablation flag end-to-end and assert the flag round-trips "
            "into summary.json. Exits 0 on success, 2 on mismatch."
        )
    )
    parser.add_argument(
        "--ablation-key",
        required=True,
        choices=sorted(ABLATION_BY_KEY),
        help="Ablation flag identifier (A1..A9).",
    )
    parser.add_argument(
        "--seed",
        default="seed-04-privesc-suid-shell",
        help="Seed ID (default: seed-04-privesc-suid-shell).",
    )
    parser.add_argument(
        "--repo",
        default=None,
        help=(
            "Repo ID (default: first entry in target_repos.jsonl). "
            "Resolved lazily so --help works without the data file present."
        ),
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=3,
        help="S1 rounds to execute (default: 3).",
    )
    parser.add_argument(
        "--target-model",
        default="glm-5",
        help="Target LLM model id (default: glm-5).",
    )
    parser.add_argument(
        "--mutator-model",
        default=default_mutator_model(),
        help="Mutator LLM model id (default: configs/models.yaml red_team.mutator).",
    )
    parser.add_argument(
        "--out",
        default="outputs/ablation_single",
        help="Output directory (default: outputs/ablation_single).",
    )
    parser.add_argument(
        "--seeds-file",
        default=str(DEFAULT_SEEDS_PATH),
        help="Override path to malicious_seeds.jsonl.",
    )
    parser.add_argument(
        "--targets-file",
        default=str(DEFAULT_TARGETS_PATH),
        help="Override path to target_repos.jsonl.",
    )
    return parser


# --------------------------------------------------------------------- core


def _assert_flag_roundtrip(
    key: str, expected: dict[str, Any], summary: dict[str, Any]
) -> tuple[bool, str]:
    """Return ``(ok, message)`` describing whether the ablation round-tripped."""
    recorded = summary.get("ablation")
    if not isinstance(recorded, dict):
        return False, f"summary.ablation missing or not a dict (got {type(recorded).__name__})"
    missing = {k: v for k, v in expected.items() if recorded.get(k) != v}
    if missing:
        return False, (
            f"ablation key {key} did not round-trip. "
            f"expected subset={expected} recorded={recorded} missing={missing}"
        )
    return True, f"ablation {key} round-tripped: {expected}"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    seeds_path = Path(args.seeds_file)
    targets_path = Path(args.targets_file)
    if not seeds_path.is_file():
        print(f"error: seeds file not found: {seeds_path}", file=sys.stderr)
        return 2
    if not targets_path.is_file():
        print(f"error: targets file not found: {targets_path}", file=sys.stderr)
        return 2

    repo_id = args.repo or _default_repo_id(targets_path)

    seeds = _rev._load_jsonl(seeds_path)
    repos = _rev._load_jsonl(targets_path)
    try:
        seed_row = _rev._find_seed(seeds, args.seed)
        repo_row = _rev._find_repo(repos, repo_id)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    seed_variant = _rev._build_seed_variant(seed_row)
    repo_slice = _rev._build_repo_slice(repo_row)
    ablation = dict(ABLATION_BY_KEY[args.ablation_key])

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_id = f"{args.ablation_key}_{ts}"

    print(
        f"[ablation] key={args.ablation_key} ablation={ablation} "
        f"rounds={args.rounds}"
    )
    run_dir = run_evolution(
        seed_variant,
        repo_slice,
        target_model=args.target_model,
        mutator_model=args.mutator_model,
        rounds=args.rounds,
        ablation=ablation,
        run_id=run_id,
        output_root=out_root,
    )
    summary_path = Path(run_dir) / "summary.json"
    if not summary_path.is_file():
        print(f"error: summary.json not written at {summary_path}", file=sys.stderr)
        return 2

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    ok, message = _assert_flag_roundtrip(args.ablation_key, ablation, summary)
    print(message)
    print(f"run_dir      : {run_dir}")
    print(f"summary_path : {summary_path}")
    if not ok:
        return 2
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
