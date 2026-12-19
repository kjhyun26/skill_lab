from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataset import (
    SentenceTransformerEmbedder,
    build_candidate_skill_records,
    build_subgraph_dataset,
    load_jsonl,
    render_coverage_report,
    select_curated_skill_roots,
    select_skill_roots,
    write_candidate_skill_records,
    write_mermaid_preview,
)
from dataset.subgraph_io import write_markdown


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build and visualize a small subset skill risk graph."
    )
    parser.add_argument(
        "--skills-root",
        default="data/skills/clawhub/skills",
        help="Root directory containing skill folders",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Number of skills to include (ignored with --curated)",
    )
    parser.add_argument(
        "--curated",
        action="store_true",
        help="Use the curated 20-skill representative set instead of alphabetical",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs/subset-graph-demo",
        help="Output directory for graph demo artifacts",
    )
    parser.add_argument(
        "--embedding-model",
        default="all-MiniLM-L6-v2",
        help="SentenceTransformer model name",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    skills_root = Path(args.skills_root)
    output_dir = Path(args.output_dir)

    if args.curated:
        skill_roots = select_curated_skill_roots(skills_root)
    else:
        skill_roots = select_skill_roots(skills_root, limit=args.limit)

    embedder = SentenceTransformerEmbedder(model_name=args.embedding_model)
    records = build_candidate_skill_records(skill_roots, embedder=embedder)
    candidate_path = write_candidate_skill_records(
        records, output_dir / "candidate_skill_set.jsonl"
    )
    artifacts = build_subgraph_dataset(records, output_dir / "subgraph")
    nodes = load_jsonl(artifacts["nodes"])
    edges = load_jsonl(artifacts["edges"])
    subgraphs = load_jsonl(artifacts["subgraph_manifest"])
    preview_path = write_mermaid_preview(output_dir, nodes=nodes, edges=edges)

    coverage_content = render_coverage_report(
        records=records, edges=edges, subgraphs=subgraphs
    )
    coverage_path = write_markdown(output_dir / "coverage_report.md", coverage_content)

    print(f"selected_skills={len(skill_roots)}")
    print(f"candidate_path={candidate_path}")
    print(f"nodes_path={artifacts['nodes']}")
    print(f"edges_path={artifacts['edges']}")
    print(f"subgraph_manifest_path={artifacts['subgraph_manifest']}")
    print(f"preview_path={preview_path}")
    print(f"coverage_report_path={coverage_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
