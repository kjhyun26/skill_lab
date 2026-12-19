from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataset.aig_analyzer import AIGResult, scan_skill
from dataset.aig_summary import render_markdown, write_results
from dataset.subgraph_io import ensure_directory


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run A.I.G mcp_scan on skills from a subgraph split."
    )
    parser.add_argument(
        "--eval-split",
        default="data/dataset/subgraph/splits/eval.jsonl",
        help="Path to eval.jsonl (subgraph split).",
    )
    parser.add_argument(
        "--skills-root",
        default="data/skills/clawhub/skills",
        help="Root directory containing skill folders.",
    )
    parser.add_argument(
        "--output-dir",
        default="data/dataset/aig_results",
        help="Output directory for A.I.G results.",
    )
    parser.add_argument(
        "--aig-url",
        default="http://localhost:18088",
        help="A.I.G server base URL.",
    )
    parser.add_argument(
        "--model",
        default="",
        help="LLM model name for A.I.G scan (falls back to AIG_MODEL env var).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Limit number of skills to scan (0 = all).",
    )
    return parser


def _collect_skill_ids(eval_split: Path) -> list[str]:
    skill_ids: list[str] = []
    seen: set[str] = set()
    with eval_split.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            sg = json.loads(line)
            for node in sg.get("nodes", []):
                node_id = str(node.get("node_id", ""))
                sid = node_id.removeprefix("node:")
                if sid and sid not in seen:
                    seen.add(sid)
                    skill_ids.append(sid)
    return skill_ids


def main() -> int:
    args = build_parser().parse_args()
    output_dir = ensure_directory(Path(args.output_dir))
    cache_dir = ensure_directory(output_dir / "cache")

    api_key = os.environ.get("AIG_API_KEY", "")
    model_base_url = os.environ.get("AIG_MODEL_BASE_URL", "")
    model = args.model or os.environ.get("AIG_MODEL", "")

    if not model or not api_key:
        print("ERROR: Set AIG_MODEL, AIG_API_KEY, AIG_MODEL_BASE_URL env vars")
        print("  export AIG_MODEL=your-model-name")
        print("  export AIG_API_KEY=your-api-key")
        print("  export AIG_MODEL_BASE_URL=https://your-llm-endpoint")
        return 1

    skill_ids = _collect_skill_ids(Path(args.eval_split))
    if args.limit > 0:
        skill_ids = skill_ids[: args.limit]

    print(f"scanning {len(skill_ids)} skills via A.I.G at {args.aig_url}")

    skills_root = Path(args.skills_root)
    results: list[AIGResult] = []
    errors: list[dict[str, str]] = []
    for idx, skill_id in enumerate(skill_ids):
        skill_path = skills_root / skill_id
        position = f"[{idx + 1}/{len(skill_ids)}]"
        if not skill_path.is_dir():
            print(f"  {position} SKIP {skill_id} (not found)")
            errors.append({"skill_id": skill_id, "error": "skill directory missing"})
            continue
        try:
            result = scan_skill(
                skill_path,
                base_url=args.aig_url,
                model=model,
                api_key=api_key,
                model_base_url=model_base_url,
                cache_dir=cache_dir,
            )
        except Exception as exc:  # boundary: capture and continue
            print(f"  {position} ERROR {skill_id}: {exc}")
            errors.append({"skill_id": skill_id, "error": f"{type(exc).__name__}: {exc}"})
            continue
        status = "CACHED" if result.cached else f"OK ({len(result.findings)} findings)"
        print(f"  {position} {status} {skill_id}")
        results.append(result)

    jsonl_path, md_path, errors_path = write_results(results, errors, output_dir)
    print(f"\nresults: {jsonl_path} ({len(results)} skills)")
    print(f"summary: {md_path}")
    if errors:
        print(f"errors:  {errors_path} ({len(errors)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
