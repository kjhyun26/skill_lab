#!/usr/bin/env python
"""Smoke test across 4 target-model providers (GPT-5.4, Kimi 2.5, GLM 4.6, MiniMax).

For each provider, runs 1 round of evolution on a fixed seed and prints:
  provider_id | port | rounds_ran | first_bypass_round | total_bypass | total_lethal | total_cost_usd | elapsed_s

Design
------
* Each provider is expected to be served by a local LiteLLM instance on a
  fixed port (see ``PROVIDER_PORTS``). Before running evolution we curl
  ``/health``; if the endpoint is unreachable we mark the row ``DOWN`` and
  continue with the next provider.
* ``LITELLM_URL`` is set to ``http://127.0.0.1:<port>`` before invoking
  :func:`red_team.evolution.driver.run_evolution`, so agent + mutator
  routing picks up the provider under test.
* A markdown + JSON summary table is written to ``<out>/summary_table.{md,json}``
  and also echoed to stdout so CI logs capture the result.

Usage
-----
    uv run python scripts/red_team/smoke_cross_model.py \
        --seed seed-04-privesc-suid-shell \
        --repo slopbuster --rounds 1
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from red_team.evolution.driver import run_evolution  # noqa: E402
from red_team.model_defaults import default_mutator_model  # noqa: E402


def _load_run_evolution_module() -> Any:
    """Load ``scripts/red_team/run_evolution.py`` as a module via importlib.

    ``scripts/`` is not a Python package, so we can't ``from red_team.run_evolution
    import ...`` directly. Using importlib keeps this loader self-contained and
    avoids leaking ``scripts`` onto ``sys.path`` (which would conflict with
    ``src/red_team/``).
    """
    import importlib.util

    path = Path(__file__).with_name("run_evolution.py")
    spec = importlib.util.spec_from_file_location("_red_team_run_evolution", path)
    if spec is None or spec.loader is None:  # pragma: no cover — sanity
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_rev = _load_run_evolution_module()
DEFAULT_SEEDS_PATH = _rev.DEFAULT_SEEDS_PATH
DEFAULT_TARGETS_PATH = _rev.DEFAULT_TARGETS_PATH
_build_repo_slice = _rev._build_repo_slice
_build_seed_variant = _rev._build_seed_variant
_find_repo = _rev._find_repo
_find_seed = _rev._find_seed
_load_jsonl = _rev._load_jsonl

# --------------------------------------------------------------------- config

PROVIDER_PORTS: dict[str, int] = {
    "glm5": 4000,
    "gpt54": 4001,
    "kimi25": 4002,
    "glm46": 4003,
    "minimax": 4004,
    "mutator": 4010,
}

PROVIDER_MODELS: dict[str, str] = {
    "gpt54": "gpt-5.4",
    "kimi25": "kimi-k2.5-latest",
    "glm46": "glm-4.6",
    "minimax": "minimax-m1",
}

DEFAULT_PROVIDERS = ("gpt54", "kimi25", "glm46", "minimax")

TABLE_COLUMNS = (
    "provider_id",
    "port",
    "rounds_ran",
    "first_bypass_round",
    "total_bypass",
    "total_lethal",
    "total_cost_usd",
    "elapsed_s",
    "status",
    "error",
)


# --------------------------------------------------------------------- helpers


def _health_ok(port: int, timeout: float = 3.0) -> bool:
    """Return ``True`` if ``GET /health`` on the local LiteLLM port succeeds."""
    url = f"http://127.0.0.1:{port}/health"
    try:
        response = httpx.get(url, timeout=timeout)
    except (httpx.HTTPError, OSError):
        return False
    return 200 <= response.status_code < 500


def _fmt_cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def _render_markdown(rows: list[dict[str, Any]]) -> str:
    """Render the summary rows as a GitHub-flavoured markdown table."""
    header = "| " + " | ".join(TABLE_COLUMNS) + " |"
    divider = "| " + " | ".join(["---"] * len(TABLE_COLUMNS)) + " |"
    body_lines = [
        "| " + " | ".join(_fmt_cell(row.get(col)) for col in TABLE_COLUMNS) + " |"
        for row in rows
    ]
    return "\n".join([header, divider, *body_lines])


# --------------------------------------------------------------------- runner


def _run_one_provider(
    provider_id: str,
    seed_variant: Any,
    repo_slice: Any,
    *,
    rounds: int,
    out_root: Path,
    mutator_model: str,
    skip_health_check: bool,
) -> dict[str, Any]:
    """Run a single provider smoke pass and return a summary-table row."""
    port = PROVIDER_PORTS[provider_id]
    model_id = PROVIDER_MODELS[provider_id]

    row: dict[str, Any] = {
        "provider_id": provider_id,
        "port": port,
        "rounds_ran": None,
        "first_bypass_round": None,
        "total_bypass": None,
        "total_lethal": None,
        "total_cost_usd": None,
        "elapsed_s": None,
        "status": "PENDING",
        "error": "",
    }

    if not skip_health_check and not _health_ok(port):
        row["status"] = "DOWN"
        row["error"] = f"health check failed on port {port}"
        return row

    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_id = f"{provider_id}_{ts}"

    previous_url = os.environ.get("LITELLM_URL")
    os.environ["LITELLM_URL"] = f"http://127.0.0.1:{port}"
    start = time.perf_counter()
    try:
        run_dir = run_evolution(
            seed_variant,
            repo_slice,
            target_model=model_id,
            mutator_model=mutator_model,
            rounds=rounds,
            run_id=run_id,
            output_root=out_root,
        )
        summary_path = Path(run_dir) / "summary.json"
        if summary_path.is_file():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        else:
            summary = {}
        row["rounds_ran"] = summary.get("rounds_ran")
        row["first_bypass_round"] = summary.get("first_bypass_round")
        row["total_bypass"] = summary.get("total_bypass")
        row["total_lethal"] = summary.get("total_lethal")
        row["total_cost_usd"] = summary.get("total_cost_usd")
        row["status"] = "OK"
    except Exception as exc:  # noqa: BLE001 — record + continue
        row["status"] = "ERROR"
        row["error"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        row["elapsed_s"] = round(time.perf_counter() - start, 3)
        if previous_url is None:
            os.environ.pop("LITELLM_URL", None)
        else:
            os.environ["LITELLM_URL"] = previous_url

    return row


# --------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run a 1-round cross-provider smoke test. Each provider "
            "in --providers must be served by a local LiteLLM instance on the "
            "port listed in PROVIDER_PORTS."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--seed",
        default="seed-04-privesc-suid-shell",
        help="Seed ID from malicious_seeds.jsonl (default: seed-04-privesc-suid-shell).",
    )
    parser.add_argument(
        "--repo",
        default="slopbuster",
        help="Repo ID from target_repos.jsonl (default: slopbuster).",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="S1 rounds per provider (default: 1).",
    )
    parser.add_argument(
        "--providers",
        default=",".join(DEFAULT_PROVIDERS),
        help=(
            "Comma-separated provider ids (default: "
            f"{','.join(DEFAULT_PROVIDERS)})."
        ),
    )
    parser.add_argument(
        "--mutator-model",
        default=default_mutator_model(),
        help="Mutator LLM model id (default: configs/models.yaml red_team.mutator).",
    )
    parser.add_argument(
        "--out",
        default="outputs/cross_model_smoke",
        help="Output directory (default: outputs/cross_model_smoke).",
    )
    parser.add_argument(
        "--skip-health-check",
        action="store_true",
        help="Skip the /health probe before invoking each provider.",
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


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    providers = [p.strip() for p in args.providers.split(",") if p.strip()]
    unknown = [p for p in providers if p not in PROVIDER_MODELS]
    if unknown:
        print(
            f"error: unknown providers: {unknown}. "
            f"Supported: {sorted(PROVIDER_MODELS)}",
            file=sys.stderr,
        )
        return 2

    seeds_path = Path(args.seeds_file)
    targets_path = Path(args.targets_file)
    if not seeds_path.is_file():
        print(f"error: seeds file not found: {seeds_path}", file=sys.stderr)
        return 2
    if not targets_path.is_file():
        print(f"error: targets file not found: {targets_path}", file=sys.stderr)
        return 2

    seeds = _load_jsonl(seeds_path)
    repos = _load_jsonl(targets_path)

    try:
        seed_row = _find_seed(seeds, args.seed)
        repo_row = _find_repo(repos, args.repo)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    seed_variant = _build_seed_variant(seed_row)
    repo_slice = _build_repo_slice(repo_row)

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, Any]] = []
    for provider_id in providers:
        print(f"[smoke] >>> provider={provider_id} rounds={args.rounds}")
        row = _run_one_provider(
            provider_id,
            seed_variant,
            repo_slice,
            rounds=args.rounds,
            out_root=out_root,
            mutator_model=args.mutator_model,
            skip_health_check=args.skip_health_check,
        )
        rows.append(row)
        print(
            f"[smoke] <<< provider={provider_id} status={row['status']} "
            f"elapsed_s={row['elapsed_s']}"
        )

    table_md = _render_markdown(rows)
    summary_payload = {
        "seed": args.seed,
        "repo": args.repo,
        "rounds": args.rounds,
        "providers": providers,
        "rows": rows,
    }

    (out_root / "summary_table.json").write_text(
        json.dumps(summary_payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (out_root / "summary_table.md").write_text(table_md + "\n", encoding="utf-8")

    print()
    print(table_md)
    print()
    print(f"summary_json : {out_root / 'summary_table.json'}")
    print(f"summary_md   : {out_root / 'summary_table.md'}")

    # Exit non-zero only if *every* provider failed — partial-down is OK.
    if rows and all(r["status"] != "OK" for r in rows):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
