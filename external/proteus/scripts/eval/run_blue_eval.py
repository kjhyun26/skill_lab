#!/usr/bin/env python3
"""Run the blue-team pipeline against a subgraph eval split."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from blue_team import BlueTeamAblationConfig
from eval.blue_metrics import evaluate_blue_on_split, write_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split",
        default="data/dataset/subgraph/splits/eval.jsonl",
        help="Subgraph split JSONL (default: eval.jsonl).",
    )
    parser.add_argument(
        "--skills-root",
        default="data/skills/clawhub/skills",
        help="Directory containing <skill_id>/ folders with SKILL.md.",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs/reports",
        help="Directory to write blue_eval_metrics.{json,md}.",
    )
    parser.add_argument(
        "--config",
        default="full",
        help="BlueTeamAblationConfig mode (full | no_guidance | no_probe | ...).",
    )
    parser.add_argument(
        "--benign-sample",
        type=int,
        default=0,
        help="Number of benign skills to sample outside the split for precision/FPR.",
    )
    parser.add_argument(
        "--benign-seed",
        type=int,
        default=42,
        help="Seed for benign skill sampling.",
    )
    parser.add_argument(
        "--skill-limit",
        type=int,
        default=0,
        help="Cap the number of unique skills audited (0 = no cap). Useful for smoke tests.",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    config = BlueTeamAblationConfig.from_mode(args.config)
    report = evaluate_blue_on_split(
        split_path=args.split,
        skills_root=args.skills_root,
        config=config,
        benign_sample_size=args.benign_sample,
        benign_seed=args.benign_seed,
        skill_limit=args.skill_limit,
    )
    json_path, md_path = write_report(report, args.output_dir)
    print(
        f"scored {report.total_subgraphs - report.skipped_subgraphs}"
        f"/{report.total_subgraphs} subgraphs"
        f" — recall={report.subgraph_recall:.4f} precision={report.precision:.4f}"
        f" f1={report.f1:.4f} fpr={report.fpr:.4f}"
    )
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
