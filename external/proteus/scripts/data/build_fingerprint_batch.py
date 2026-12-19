from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataset.fingerprint_pipeline import (
    SentenceTransformerEmbedder,
    build_skill_fingerprint,
)
from dataset.subgraph_io import ensure_directory, write_jsonl_records
from shared.loaders import load_skill_artifact


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Batch fingerprint extraction for all skills."
    )
    parser.add_argument(
        "--skills-root",
        default="data/skills/clawhub/skills",
        help="Root directory containing skill folders",
    )
    parser.add_argument(
        "--output-dir",
        default="data/dataset/fingerprint",
        help="Output directory for fingerprint JSONL",
    )
    parser.add_argument(
        "--embedding-model",
        default="all-MiniLM-L6-v2",
        help="SentenceTransformer model name",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=64,
        help="Embedding batch size",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Limit number of skills (0 = all)",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    skills_root = Path(args.skills_root)
    output_dir = ensure_directory(Path(args.output_dir))

    skill_dirs = sorted(
        p for p in skills_root.iterdir()
        if p.is_dir() and (p / "SKILL.md").exists()
    )
    if args.limit > 0:
        skill_dirs = skill_dirs[: args.limit]

    total = len(skill_dirs)
    print(f"found {total} skills with SKILL.md")

    # Phase 1: load artifacts + collect texts for batch embedding
    print("phase 1: loading artifacts...")
    artifacts = []
    skipped: list[dict[str, str]] = []
    for idx, skill_dir in enumerate(skill_dirs):
        try:
            artifact = load_skill_artifact(skill_dir)
            artifacts.append(artifact)
        except Exception as exc:
            skipped.append({"skill_id": skill_dir.name, "reason": str(exc)})
        if (idx + 1) % 5000 == 0:
            print(f"  loaded {idx + 1}/{total} ({len(skipped)} skipped)")

    print(f"  loaded {len(artifacts)} artifacts, {len(skipped)} skipped")

    # Phase 2: batch embedding
    print("phase 2: batch embedding...")
    embedder = SentenceTransformerEmbedder(model_name=args.embedding_model)
    model = embedder._load_model()
    texts = [a.skill_doc for a in artifacts]

    t0 = time.time()
    raw_vectors = model.encode(texts)
    t1 = time.time()
    print(f"  embedded {len(texts)} docs in {t1 - t0:.1f}s")

    embeddings: list[list[float]] = [
        [float(x) for x in vec] for vec in raw_vectors
    ]

    # Phase 3: build fingerprints
    print("phase 3: building fingerprints...")
    records: list[dict[str, object]] = []
    for idx, (artifact, embedding) in enumerate(zip(artifacts, embeddings)):
        try:
            record = build_skill_fingerprint(
                artifact,
                cluster_id="",
                category="batch",
                heat_tier="unknown",
                doc_embedding=embedding,
                embedding_model=args.embedding_model,
            )
            records.append(record.to_dict())
        except Exception as exc:
            skipped.append({"skill_id": artifact.skill_id, "reason": str(exc)})
        if (idx + 1) % 5000 == 0:
            print(f"  processed {idx + 1}/{len(artifacts)}")

    # Write outputs
    fp_path = write_jsonl_records(output_dir / "skill_fingerprints.jsonl", records)
    skipped_path = output_dir / "skipped.jsonl"
    skipped_path.write_text(
        "\n".join(json.dumps(s, ensure_ascii=False) for s in skipped) + "\n",
        encoding="utf-8",
    )

    print(f"\nresults:")
    print(f"  fingerprints: {fp_path} ({len(records)} records)")
    print(f"  skipped: {skipped_path} ({len(skipped)} records)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
