from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataset.cluster_pipeline import run_cluster_pipeline
from dataset.subgraph_io import ensure_directory


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cluster skill fingerprints and select candidates."
    )
    parser.add_argument(
        "--input",
        default="data/dataset/fingerprint/skill_fingerprints.jsonl",
        help="Path to skill_fingerprints.jsonl",
    )
    parser.add_argument(
        "--output-dir",
        default="data/dataset/fingerprint",
        help="Output directory",
    )
    parser.add_argument(
        "--n-clusters",
        type=int,
        default=500,
        help="Number of clusters",
    )
    parser.add_argument(
        "--max-per-cluster",
        type=int,
        default=15,
        help="Max candidates per cluster",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    output_dir = ensure_directory(Path(args.output_dir))

    results = run_cluster_pipeline(
        Path(args.input),
        output_dir,
        n_clusters=args.n_clusters,
        max_per_cluster=args.max_per_cluster,
    )

    for key, path in results.items():
        print(f"{key}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
