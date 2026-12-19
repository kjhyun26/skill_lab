"""Build the full NetworkX-based graph dataset with multi-hop attack paths.

Usage:
    uv run --group dataset python scripts/data/build_graph_dataset.py \
        --input data/dataset/candidate_skill_set.jsonl \
        --output-dir data/dataset/graph

Options:
    --max-hops          Maximum path length (default: 5)
    --total-budget      Hard cap on enumerated paths (default: 500000)
    --max-per-pair      Max paths per (entry,exit) pair (default: 3)
    --min-embedding     Minimum embedding coherence score (default: 0.15)
    --max-per-hop       Max subgraphs per hop stratum after pruning (default: 5000)
    --max-per-cluster   Max paths per cluster signature (default: 5)
    --seed              Random seed (default: 42)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataset.graph_builder import build_graph_dataset
from shared.schemas.subgraph_schema import skill_fingerprint_from_record

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Build NetworkX graph dataset with multi-hop attack paths."
    )
    p.add_argument("--input", required=True, help="Path to candidate_skill_set.jsonl")
    p.add_argument("--output-dir", required=True, help="Directory for graph artifacts")
    p.add_argument("--max-hops", type=int, default=5, help="Max path length")
    p.add_argument("--budget-per-hop", type=int, default=50_000, help="Path budget per hop length")
    p.add_argument("--max-per-pair", type=int, default=3, help="Max paths per entry/exit pair")
    p.add_argument("--min-embedding", type=float, default=0.15, help="Min embedding score")
    p.add_argument("--max-per-hop", type=int, default=5000, help="Max per hop stratum")
    p.add_argument("--max-per-cluster", type=int, default=5, help="Max per cluster signature")
    p.add_argument("--seed", type=int, default=42, help="Random seed")
    return p


def main() -> int:
    args = build_parser().parse_args()
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)

    records = []
    with input_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            records.append(skill_fingerprint_from_record(json.loads(line)))

    logging.getLogger(__name__).info("Loaded %d fingerprint records", len(records))

    result = build_graph_dataset(
        records,
        output_dir,
        max_hops=args.max_hops,
        max_paths_per_pair=args.max_per_pair,
        budget_per_hop=args.budget_per_hop,
        min_embedding_score=args.min_embedding,
        max_per_hop_stratum=args.max_per_hop,
        max_per_cluster_signature=args.max_per_cluster,
        seed=args.seed,
    )

    for key, path in sorted(result.items()):
        print(f"  {key}: {path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
