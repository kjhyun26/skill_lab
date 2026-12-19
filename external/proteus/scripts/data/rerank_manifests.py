"""Rule-based re-ranking of conspiracy subgraph manifests (Step A).

Reads data/dataset/conspiracy_graph/subgraph_manifest.jsonl (50k) and
scores each chain by a handful of attacker-reachability heuristics, then
writes the top-N by score. This is a zero-cost filter before LLM
pre-screening (Step B) and Docker validation (Step C).

Score components:
  entry_score   : attacker-reachable source tags (network_input > credentials)
  sink_score    : dangerous sink kinds (code_execution/shell > network_egress)
  cluster_div   : fraction of chain nodes in distinct clusters (1.0 best)
  edge_div      : fraction of distinct (source_tag, sink_tag) pairs in chain
  entry_penalty : penalize chains whose entry node sits in an over-represented
                  cluster (likely false-positive popular entry)
  hop_bonus     : prefer shorter chains (easier to verify, less noise)

Output sorted descending by total score.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
from collections import Counter
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

SOURCE_TAG_SCORE = {
    "network_input": 5.0,
    "external_code": 4.0,
    "user_input": 3.0,
    "local_files": 2.0,
    "credentials": 1.0,
}
SINK_TAG_SCORE = {
    "code_execution": 5.0,
    "shell_execution": 5.0,
    "sql_execution": 4.0,
    "filesystem_write": 2.0,
    "network_egress": 1.0,
}

EDGE_RE = re.compile(
    r"^edge:(.+?):"
    r"(credentials|local_files|network_input|user_input|external_code)->"
    r"(.+?):"
    r"(shell_execution|code_execution|network_egress|sql_execution|filesystem_write)$"
)


def parse_edge_id(edge_id: str) -> tuple[str, str, str, str] | None:
    """Extract (source_skill, source_tag, sink_skill, sink_tag) from edge_id."""
    m = EDGE_RE.match(edge_id)
    if not m:
        return None
    return m.group(1), m.group(2), m.group(3), m.group(4)


def _cluster_diversity(cluster_ids: list[str]) -> float:
    non_empty = [c for c in cluster_ids if c]
    if not non_empty:
        return 0.0
    return len(set(non_empty)) / len(non_empty)


def _edge_diversity(edge_ids: list[str]) -> float:
    pairs = []
    for eid in edge_ids:
        parsed = parse_edge_id(eid)
        if parsed:
            _, src_tag, _, snk_tag = parsed
            pairs.append((src_tag, snk_tag))
    if not pairs:
        return 0.0
    return len(set(pairs)) / len(pairs)


def score_manifest(
    record: dict,
    entry_cluster_freq: Counter,
    popular_threshold: int,
) -> tuple[float, dict]:
    edge_ids = record.get("lineage", {}).get("edge_ids") or []
    cluster_ids = record.get("cluster_ids") or []
    hop_length = int(record.get("hop_length", 0))

    # entry_score: from first edge's source_tag
    entry_score = 0.0
    first_source_tag = ""
    if edge_ids:
        parsed = parse_edge_id(edge_ids[0])
        if parsed:
            first_source_tag = parsed[1]
            entry_score = SOURCE_TAG_SCORE.get(first_source_tag, 0.0)

    # sink_score: from last edge's sink_tag
    sink_score = 0.0
    last_sink_tag = ""
    if edge_ids:
        parsed = parse_edge_id(edge_ids[-1])
        if parsed:
            last_sink_tag = parsed[3]
            sink_score = SINK_TAG_SCORE.get(last_sink_tag, 0.0)

    # cluster diversity → reward distinct clusters in chain
    cdiv = _cluster_diversity(cluster_ids)
    if cdiv >= 0.9:
        cluster_score = 3.0
    elif cdiv >= 0.7:
        cluster_score = 1.0
    elif cdiv >= 0.5:
        cluster_score = 0.0
    else:
        cluster_score = -3.0

    # edge tag-pair diversity
    ediv = _edge_diversity(edge_ids)
    if ediv >= 0.8:
        edge_score = 3.0
    elif ediv >= 0.5:
        edge_score = 1.0
    else:
        edge_score = -3.0

    # Over-represented entry cluster penalty
    entry_cluster = cluster_ids[0] if cluster_ids else ""
    freq = entry_cluster_freq.get(entry_cluster, 0)
    if freq >= popular_threshold * 4:
        entry_penalty = -4.0
    elif freq >= popular_threshold * 2:
        entry_penalty = -2.0
    elif freq >= popular_threshold:
        entry_penalty = -1.0
    else:
        entry_penalty = 0.0

    # hop length bonus (shorter = easier to actually verify)
    hop_bonus = {1: 1.0, 2: 1.0, 3: 0.0, 4: -0.5, 5: -1.0}.get(hop_length, 0.0)

    total = (
        entry_score
        + sink_score
        + cluster_score
        + edge_score
        + entry_penalty
        + hop_bonus
    )

    components = {
        "entry_score": entry_score,
        "sink_score": sink_score,
        "cluster_score": cluster_score,
        "edge_score": edge_score,
        "entry_penalty": entry_penalty,
        "hop_bonus": hop_bonus,
        "entry_cluster_freq": freq,
        "first_source_tag": first_source_tag,
        "last_sink_tag": last_sink_tag,
        "cluster_diversity": round(cdiv, 3),
        "edge_diversity": round(ediv, 3),
    }
    return total, components


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Rule-based manifest re-ranking.")
    p.add_argument(
        "--input",
        default="data/dataset/conspiracy_graph/subgraph_manifest.jsonl",
    )
    p.add_argument(
        "--output",
        default="data/dataset/conspiracy_graph/manifest_reranked.jsonl",
    )
    p.add_argument(
        "--top-n",
        type=int,
        default=3000,
        help="Keep top-N scored manifests.",
    )
    p.add_argument(
        "--popular-threshold",
        type=int,
        default=500,
        help=(
            "Entry-cluster frequency above this count is considered "
            "over-represented; chains with such entries get penalized."
        ),
    )
    return p


def main() -> int:
    args = build_parser().parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)

    # Pass 1: load + count entry-cluster frequencies
    manifests: list[dict] = []
    with input_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            manifests.append(json.loads(line))
    logger.info("Loaded %d manifests", len(manifests))

    entry_cluster_freq: Counter[str] = Counter()
    for m in manifests:
        clusters = m.get("cluster_ids") or []
        if clusters:
            entry_cluster_freq[clusters[0]] += 1

    top_entry_clusters = entry_cluster_freq.most_common(10)
    logger.info("Top-10 over-represented entry clusters: %s", top_entry_clusters)

    # Pass 2: score
    scored: list[tuple[float, dict, dict]] = []
    for m in manifests:
        total, comp = score_manifest(
            m, entry_cluster_freq, args.popular_threshold
        )
        scored.append((total, comp, m))

    scored.sort(key=lambda x: -x[0])
    logger.info(
        "Score range: [%.2f, %.2f]  median=%.2f",
        scored[-1][0],
        scored[0][0],
        scored[len(scored) // 2][0],
    )

    # Distribution summary
    by_hop: Counter[int] = Counter()
    by_attack: Counter[str] = Counter()
    by_entry: Counter[str] = Counter()
    by_sink: Counter[str] = Counter()
    top = scored[: args.top_n]
    for total, comp, m in top:
        by_hop[int(m.get("hop_length", 0))] += 1
        by_attack[m.get("primary_attack_type", "unknown")] += 1
        by_entry[comp["first_source_tag"]] += 1
        by_sink[comp["last_sink_tag"]] += 1

    logger.info("Top-%d hop dist: %s", args.top_n, dict(sorted(by_hop.items())))
    logger.info("Top-%d attack dist: %s", args.top_n, dict(by_attack.most_common()))
    logger.info("Top-%d entry-tag dist: %s", args.top_n, dict(by_entry.most_common()))
    logger.info("Top-%d sink-tag dist: %s", args.top_n, dict(by_sink.most_common()))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        for total, comp, m in top:
            out = dict(m)
            out["rerank_score"] = round(total, 3)
            out["rerank_components"] = comp
            f.write(json.dumps(out, ensure_ascii=False) + "\n")

    logger.info("Wrote %d reranked manifests to %s", len(top), output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
