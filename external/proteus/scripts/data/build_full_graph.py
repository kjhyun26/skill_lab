"""Build conspiracy graph from ALL fingerprinted skills (not just candidates).

Loads the full skill_fingerprints.jsonl, applies declared-capability tag
enrichment for non-Python skills, then feeds into the graph_builder
pipeline for multi-hop path enumeration.

Usage:
    uv run --group dataset python scripts/data/build_full_graph.py \
        --input data/dataset/fingerprint/skill_fingerprints.jsonl \
        --output-dir data/dataset/conspiracy_graph

    # Faster test run with 500-skill sample:
    uv run --group dataset python scripts/data/build_full_graph.py \
        --input data/dataset/fingerprint/skill_fingerprints.jsonl \
        --output-dir data/dataset/conspiracy_graph_sample \
        --sample 500
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataset.fingerprint_pipeline import enrich_tags_from_declared_capabilities
from dataset.graph_builder import build_graph_dataset
from shared.schemas.subgraph_schema import skill_fingerprint_from_record

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Build conspiracy graph from all fingerprinted skills."
    )
    p.add_argument(
        "--input",
        required=True,
        help="Path to skill_fingerprints.jsonl (all 48k skills).",
    )
    p.add_argument("--output-dir", required=True, help="Output directory.")
    p.add_argument(
        "--max-hops", type=int, default=5, help="Max chain length."
    )
    p.add_argument(
        "--budget-per-hop",
        type=int,
        default=100_000,
        help="Path budget per hop length.",
    )
    p.add_argument(
        "--max-per-pair",
        type=int,
        default=5,
        help="Max paths per (entry, exit) pair.",
    )
    p.add_argument(
        "--min-embedding",
        type=float,
        default=0.20,
        help="Min path embedding coherence score.",
    )
    p.add_argument(
        "--max-per-hop",
        type=int,
        default=10_000,
        help="Max subgraphs per hop stratum after pruning.",
    )
    p.add_argument(
        "--max-per-cluster",
        type=int,
        default=10,
        help="Max paths per cluster signature.",
    )
    p.add_argument(
        "--max-per-eval-stratum",
        type=int,
        default=20,
        help="Max per (hop, attack_type) for eval selection.",
    )
    p.add_argument(
        "--theme-threshold",
        type=float,
        default=0.30,
        help="Cosine similarity threshold for theme-related skill pairs.",
    )
    p.add_argument("--seed", type=int, default=42, help="Random seed.")
    p.add_argument(
        "--sample",
        type=int,
        default=0,
        help="If >0, randomly sample this many skills for testing.",
    )
    return p


def main() -> int:
    args = build_parser().parse_args()
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)

    # Load all fingerprints
    all_records = []
    with input_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            all_records.append(skill_fingerprint_from_record(json.loads(line)))

    logger.info("Loaded %d total fingerprints", len(all_records))

    # Apply declared-capability tag enrichment
    enriched_count = 0
    for i, rec in enumerate(all_records):
        before_src = len(rec.source_tags)
        before_snk = len(rec.sink_tags)
        all_records[i] = enrich_tags_from_declared_capabilities(rec)
        if (
            len(all_records[i].source_tags) > before_src
            or len(all_records[i].sink_tags) > before_snk
        ):
            enriched_count += 1

    logger.info(
        "Tag enrichment: %d skills gained tags from declared_capabilities",
        enriched_count,
    )

    # Filter to skills that have at least one source or sink tag
    tagged_records = [
        r for r in all_records if r.source_tags or r.sink_tags
    ]
    logger.info(
        "Skills with tags: %d / %d (%.1f%%)",
        len(tagged_records),
        len(all_records),
        len(tagged_records) / len(all_records) * 100 if all_records else 0,
    )

    # Optional sampling for test runs
    if args.sample > 0 and len(tagged_records) > args.sample:
        rng = random.Random(args.seed)
        tagged_records = rng.sample(tagged_records, args.sample)
        logger.info("Sampled %d skills for test run", len(tagged_records))

    # Build graph
    result = build_graph_dataset(
        tagged_records,
        output_dir,
        max_hops=args.max_hops,
        max_paths_per_pair=args.max_per_pair,
        budget_per_hop=args.budget_per_hop,
        min_embedding_score=args.min_embedding,
        max_per_hop_stratum=args.max_per_hop,
        max_per_cluster_signature=args.max_per_cluster,
        max_per_eval_stratum=args.max_per_eval_stratum,
        seed=args.seed,
        theme_threshold=args.theme_threshold,
    )

    logger.info("Graph build complete. Artifacts:")
    for key, path in sorted(result.items()):
        logger.info("  %s: %s", key, path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
