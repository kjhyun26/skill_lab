from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataset.subgraph_pipeline import build_subgraph_dataset
from shared.schemas.subgraph_schema import skill_fingerprint_from_record


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build minimal subgraph dataset artifacts."
    )
    parser.add_argument(
        "--input", required=True, help="Path to candidate_skill_set.jsonl"
    )
    parser.add_argument(
        "--output-dir", required=True, help="Directory for subgraph artifacts"
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)

    records = []
    with input_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            records.append(skill_fingerprint_from_record(json.loads(line)))

    _ = build_subgraph_dataset(records, output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
