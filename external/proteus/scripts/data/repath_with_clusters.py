"""Re-run BFS path enumeration on already-built nodes/edges with cluster_id merged.

Skips the ~90-minute edge construction by streaming:

  data/dataset/conspiracy_graph/nodes.jsonl
  data/dataset/conspiracy_graph/edges.jsonl
  data/dataset/fingerprint/cluster_assignments.jsonl

and rebuilding the NetworkX DiGraph with proper cluster_ids on nodes.
Then runs enumerate_attack_paths + prune_paths + paths_to_manifests, and
writes new subgraph_manifest / splits / stats / coverage artifacts.

Usage:
    uv run --group dataset python scripts/data/repath_with_clusters.py \\
        --graph-dir data/dataset/conspiracy_graph \\
        --cluster-assignments data/dataset/fingerprint/cluster_assignments.jsonl \\
        --max-per-cluster 30
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import networkx as nx  # type: ignore[import-untyped]

from core.models import RiskGraphNodeRecord, SubgraphCoverageStats
from dataset.graph_builder import (
    ENTRY_SOURCE_TAGS,
    EXIT_SINK_TAGS,
    enumerate_attack_paths,
    paths_to_manifests,
    prune_paths,
    select_evaluation_subgraphs,
)
from dataset.subgraph_io import (
    ensure_directory,
    write_json,
    write_jsonl_records,
    write_markdown,
)
from dataset.subgraph_pipeline import (
    SCHEMA_VERSION,
    render_subgraph_coverage,
    split_subgraphs,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


def load_cluster_assignments(path: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            sid = r.get("skill_id")
            cid = r.get("cluster_id")
            if sid and cid:
                mapping[str(sid)] = str(cid)
    return mapping


def load_nodes_into_graph(
    G: nx.DiGraph,
    nodes_path: Path,
    cluster_map: dict[str, str],
) -> tuple[list[RiskGraphNodeRecord], int]:
    """Stream nodes.jsonl into graph; return node records + merged-cluster count."""
    nodes: list[RiskGraphNodeRecord] = []
    merged = 0
    with nodes_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            skill_id = r.get("skill_id", "")
            cluster_id = r.get("cluster_id") or ""
            if not cluster_id and skill_id in cluster_map:
                cluster_id = cluster_map[skill_id]
                merged += 1
            source_tags = list(r.get("source_tags") or [])
            sink_tags = list(r.get("sink_tags") or [])
            bridge_tags = list(r.get("bridge_tags") or [])
            heat_tier = r.get("heat_tier", "unknown")
            is_entry = bool(set(source_tags) & ENTRY_SOURCE_TAGS)
            is_exit = bool(set(sink_tags) & EXIT_SINK_TAGS)
            node_id = r["node_id"]
            G.add_node(
                node_id,
                skill_id=skill_id,
                cluster_id=cluster_id,
                source_tags=source_tags,
                sink_tags=sink_tags,
                bridge_tags=bridge_tags,
                heat_tier=heat_tier,
                is_entry=is_entry,
                is_exit=is_exit,
            )
            # Build RiskGraphNodeRecord for downstream stats. Minimal fields.
            nodes.append(
                RiskGraphNodeRecord(
                    node_id=node_id,
                    skill_id=skill_id,
                    cluster_id=cluster_id,
                    heat_tier=heat_tier,
                    source_tags=source_tags,
                    sink_tags=sink_tags,
                    bridge_tags=bridge_tags,
                    attack_family_candidates=list(
                        r.get("attack_family_candidates") or []
                    ),
                    impl_profile=list(r.get("impl_profile") or []),
                    provenance=dict(r.get("provenance") or {}),
                )
            )
    return nodes, merged


def stream_edges_into_graph(G: nx.DiGraph, edges_path: Path) -> int:
    """Stream edges.jsonl into graph (one edge at a time, no in-memory list)."""
    count = 0
    log_every = 5_000_000
    with edges_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            src = r["source_node_id"]
            dst = r["sink_node_id"]
            source_tag = r.get("source_tag", "")
            sink_tag = r.get("sink_tag", "")
            edge_id = r.get("edge_id") or f"edge:{src}->{dst}"
            risk_type = r.get("risk_type", "")
            if G.has_edge(src, dst):
                # Merge duplicate rule-matched edges (matching build_digraph).
                edata = G[src][dst]
                edata.setdefault("risk_types", []).append(risk_type)
                edata.setdefault("edge_ids", []).append(edge_id)
                edata.setdefault("tag_pairs", []).append((source_tag, sink_tag))
            else:
                G.add_edge(
                    src,
                    dst,
                    risk_type=risk_type,
                    risk_types=[risk_type],
                    source_tag=source_tag,
                    sink_tag=sink_tag,
                    edge_id=edge_id,
                    edge_ids=[edge_id],
                    tag_pairs=[(source_tag, sink_tag)],
                )
            count += 1
            if count % log_every == 0:
                logger.info(
                    "  edges streamed: %d  (graph has %d edges)",
                    count,
                    G.number_of_edges(),
                )
    return count


def build_stats(
    nodes: list[RiskGraphNodeRecord],
    edge_count: int,
    subgraphs: list,
) -> SubgraphCoverageStats:
    """Local version of build_subgraph_stats that takes an edge count instead
    of materialising the edges list (avoids 87M object allocation)."""
    topology = Counter(sg.subgraph_type for sg in subgraphs)
    attack_families = Counter(sg.primary_attack_type for sg in subgraphs)
    roles = Counter(role for sg in subgraphs for role in sg.role_signature)
    hop_lengths = Counter(str(sg.hop_length) for sg in subgraphs)
    heat = Counter(
        signature for sg in subgraphs for signature in sg.heat_signature
    )
    difficulty = Counter(
        signature for sg in subgraphs for signature in sg.difficulty_signature
    )
    cluster_ids = {
        cluster_id for sg in subgraphs for cluster_id in sg.cluster_ids
    }
    return SubgraphCoverageStats(
        total_nodes=len(nodes),
        total_edges=edge_count,
        total_subgraphs=len(subgraphs),
        topology_distribution=dict(topology),
        attack_family_distribution=dict(attack_families),
        role_distribution=dict(roles),
        hop_length_distribution=dict(hop_lengths),
        heat_distribution=dict(heat),
        difficulty_distribution=dict(difficulty),
        cluster_coverage_count=len(cluster_ids),
        schema_version=SCHEMA_VERSION,
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(
            "Re-run BFS path enumeration on existing graph artifacts with "
            "cluster_ids merged from cluster_assignments.jsonl."
        )
    )
    p.add_argument(
        "--graph-dir",
        default="data/dataset/conspiracy_graph",
        help="Directory containing nodes.jsonl and edges.jsonl.",
    )
    p.add_argument(
        "--cluster-assignments",
        default="data/dataset/fingerprint/cluster_assignments.jsonl",
        help="skill_id → cluster_id mapping (48k entries).",
    )
    p.add_argument("--max-hops", type=int, default=5)
    p.add_argument("--budget-per-hop", type=int, default=100_000)
    p.add_argument("--max-per-pair", type=int, default=5)
    p.add_argument("--min-embedding", type=float, default=0.0,
                   help="Set 0 to disable (theme filter already applied).")
    p.add_argument("--max-per-hop-stratum", type=int, default=10_000)
    p.add_argument("--max-per-cluster", type=int, default=30)
    p.add_argument("--max-per-eval-stratum", type=int, default=20)
    p.add_argument("--seed", type=int, default=42)
    return p


def main() -> int:
    args = build_parser().parse_args()
    graph_dir = Path(args.graph_dir)
    nodes_path = graph_dir / "nodes.jsonl"
    edges_path = graph_dir / "edges.jsonl"
    cluster_path = Path(args.cluster_assignments)

    if not nodes_path.exists():
        logger.error("nodes.jsonl not found: %s", nodes_path)
        return 1
    if not edges_path.exists():
        logger.error("edges.jsonl not found: %s", edges_path)
        return 1

    # Load cluster assignments
    logger.info("Loading cluster assignments from %s", cluster_path)
    cluster_map = load_cluster_assignments(cluster_path)
    logger.info("Loaded %d cluster assignments", len(cluster_map))

    # Build empty DiGraph, add nodes with merged cluster_ids
    G = nx.DiGraph()
    logger.info("Streaming nodes into graph...")
    nodes, merged_count = load_nodes_into_graph(G, nodes_path, cluster_map)
    logger.info(
        "Loaded %d nodes (cluster_id merged from assignments for %d skills)",
        len(nodes),
        merged_count,
    )

    # Stream edges into graph
    logger.info("Streaming edges into graph (this may take several minutes)...")
    edge_count = stream_edges_into_graph(G, edges_path)
    logger.info(
        "Streamed %d edges. DiGraph now has %d nodes, %d edges",
        edge_count,
        G.number_of_nodes(),
        G.number_of_edges(),
    )

    # BFS path enumeration (already-rewritten hop-by-hop version)
    all_paths = enumerate_attack_paths(
        G,
        max_hops=args.max_hops,
        max_paths_per_pair=args.max_per_pair,
        budget_per_hop=args.budget_per_hop,
        seed=args.seed,
    )

    # Prune
    pruned_paths = prune_paths(
        all_paths,
        G,
        embeddings=None,
        min_embedding_score=args.min_embedding,
        max_per_hop_stratum=args.max_per_hop_stratum,
        max_per_cluster_signature=args.max_per_cluster,
        seed=args.seed,
    )

    # Convert to manifests
    subgraphs = paths_to_manifests(pruned_paths, G)
    logger.info("Generated %d subgraph manifests", len(subgraphs))

    # Select eval + split
    selected = select_evaluation_subgraphs(
        subgraphs, max_per_stratum=args.max_per_eval_stratum
    )
    splits = split_subgraphs(selected, seed=args.seed)

    stats = build_stats(nodes, edge_count, subgraphs)

    # Write outputs (overwrite existing manifest/stats/coverage/splits,
    # keep nodes.jsonl and edges.jsonl untouched)
    ensure_directory(graph_dir)
    manifest_path = write_jsonl_records(
        graph_dir / "subgraph_manifest.jsonl",
        [sg.to_dict() for sg in subgraphs],
    )
    stats_path = write_json(
        graph_dir / "subgraph_stats.json", stats.to_dict()
    )
    coverage_path = write_markdown(
        graph_dir / "subgraph_coverage.md",
        render_subgraph_coverage(stats),
    )

    graph_meta = {
        "total_nodes": G.number_of_nodes(),
        "total_edges": G.number_of_edges(),
        "entry_nodes": sum(
            1 for _, d in G.nodes(data=True) if d.get("is_entry")
        ),
        "exit_nodes": sum(
            1 for _, d in G.nodes(data=True) if d.get("is_exit")
        ),
        "total_paths_enumerated": len(all_paths),
        "total_paths_after_pruning": len(pruned_paths),
        "total_subgraphs": len(subgraphs),
        "max_hops": args.max_hops,
        "hop_distribution": dict(Counter(sg.hop_length for sg in subgraphs)),
        "attack_type_distribution": dict(
            Counter(sg.primary_attack_type for sg in subgraphs)
        ),
        "cluster_coverage_count": stats.cluster_coverage_count,
        "rebuild_source": "repath_with_clusters",
    }
    graph_meta_path = write_json(graph_dir / "graph_meta.json", graph_meta)

    splits_dir = ensure_directory(graph_dir / "splits")
    splits_train = write_jsonl_records(
        splits_dir / "train.jsonl",
        [sg.to_dict() for sg in splits["train"]],
    )
    splits_dev = write_jsonl_records(
        splits_dir / "dev.jsonl",
        [sg.to_dict() for sg in splits["dev"]],
    )
    splits_eval = write_jsonl_records(
        splits_dir / "eval.jsonl",
        [sg.to_dict() for sg in splits["eval"]],
    )

    logger.info("Repath complete. Artifacts:")
    for key, path in sorted({
        "subgraph_manifest": manifest_path,
        "subgraph_stats": stats_path,
        "subgraph_coverage": coverage_path,
        "graph_meta": graph_meta_path,
        "splits_train": splits_train,
        "splits_dev": splits_dev,
        "splits_eval": splits_eval,
    }.items()):
        logger.info("  %s: %s", key, path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
