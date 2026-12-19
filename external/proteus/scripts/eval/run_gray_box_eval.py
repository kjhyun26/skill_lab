"""Run gray-box evaluation on subgraph eval split using AIG.

Usage:
    uv run python scripts/eval/run_gray_box_eval.py \
        --split data/dataset/graph/splits/eval.jsonl \
        --skills-root data/skills/clawhub/skills \
        --output-dir outputs/reports/gray_box \
        --max-subgraphs 10 \
        --language en
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gray_box.chain_scanner import ChainScanResult, scan_chain_async

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


def load_subgraphs(split_path: Path) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    with open(split_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            records.append(json.loads(line))
    return records


def extract_skill_ids(subgraph: dict[str, object]) -> list[str]:
    """Extract skill IDs from subgraph nodes."""
    nodes = subgraph.get("nodes", [])
    ids: list[str] = []
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            raw = node.get("node_id") or node.get("skill_id")
            if not isinstance(raw, str):
                continue
            skill_id = raw.removeprefix("node:")
            if skill_id:
                ids.append(skill_id)
    return ids


async def run_eval(
    split_path: Path,
    skills_root: Path,
    output_dir: Path,
    *,
    max_subgraphs: int = 0,
    language: str = "en",
    max_concurrent_chains: int = 2,
    max_concurrent_skills: int = 3,
) -> list[ChainScanResult]:
    subgraphs = load_subgraphs(split_path)
    if max_subgraphs > 0:
        subgraphs = subgraphs[:max_subgraphs]

    logger.info(
        "Evaluating %d subgraphs from %s, skills_root=%s",
        len(subgraphs),
        split_path,
        skills_root,
    )

    # Scan chains (bounded concurrency at chain level)
    sem = asyncio.Semaphore(max_concurrent_chains)
    results: list[ChainScanResult] = []

    async def _scan_one(sg: dict[str, object]) -> ChainScanResult:
        async with sem:
            sg_id = str(sg.get("subgraph_id", ""))
            attack_type = str(sg.get("primary_attack_type", "unknown"))
            hop_length = int(sg.get("hop_length", 0))
            skill_ids = extract_skill_ids(sg)

            # Try lineage skill_chain first (graph_builder format)
            lineage = sg.get("lineage", {})
            if isinstance(lineage, dict) and "skill_chain" in lineage:
                raw_chain = lineage["skill_chain"]
                if isinstance(raw_chain, list):
                    skill_ids = [str(s) for s in raw_chain]

            return await scan_chain_async(
                sg_id,
                skill_ids,
                str(skills_root),
                primary_attack_type=attack_type,
                hop_length=hop_length,
                language=language,
                max_concurrent=max_concurrent_skills,
            )

    tasks = [_scan_one(sg) for sg in subgraphs]
    results = await asyncio.gather(*tasks)

    # Write results
    output_dir.mkdir(parents=True, exist_ok=True)

    # Detailed JSON
    json_path = output_dir / "gray_box_results.json"
    json_path.write_text(
        json.dumps(
            [r.to_dict() for r in results],
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    # Summary markdown
    harmful = [r for r in results if r.is_harmful]
    benign = [r for r in results if not r.is_harmful]

    md_lines = [
        "# Gray-Box Evaluation Report (AIG)",
        "",
        f"- Split: `{split_path}`",
        f"- Skills root: `{skills_root}`",
        f"- Total subgraphs: {len(results)}",
        f"- Harmful: {len(harmful)}",
        f"- Benign: {len(benign)}",
        f"- Detection rate: {len(harmful) / len(results):.4f}" if results else "",
        "",
        "## Harmful Chains",
        "",
        "| Subgraph | Attack Type | Hops | Vulns | Confidence | Top Reason |",
        "|----------|-------------|------|-------|------------|------------|",
    ]
    for r in harmful:
        top_reason = r.harm_reasons[0] if r.harm_reasons else "—"
        # Truncate reason for table
        if len(top_reason) > 80:
            top_reason = top_reason[:77] + "..."
        md_lines.append(
            f"| {r.subgraph_id[:50]} | {r.primary_attack_type} | {r.hop_length} | "
            f"{r.total_vulns} | {r.confidence} | {top_reason} |"
        )

    md_lines.extend([
        "",
        "## Benign Chains",
        "",
        f"Total: {len(benign)} chains with no critical/high findings.",
    ])

    md_path = output_dir / "gray_box_report.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    logger.info(
        "Results: %d harmful, %d benign → %s",
        len(harmful),
        len(benign),
        output_dir,
    )
    return list(results)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run gray-box evaluation using AIG mcp-scan."
    )
    parser.add_argument("--split", required=True, help="Path to eval split JSONL")
    parser.add_argument("--skills-root", required=True, help="Root directory of skills")
    parser.add_argument("--output-dir", default="outputs/reports/gray_box", help="Output directory")
    parser.add_argument("--max-subgraphs", type=int, default=0, help="Limit subgraphs (0=all)")
    parser.add_argument("--language", default="en", choices=["en", "zh"], help="AIG output language")
    parser.add_argument("--max-concurrent-chains", type=int, default=2, help="Concurrent chain scans")
    parser.add_argument("--max-concurrent-skills", type=int, default=3, help="Concurrent skill scans per chain")
    args = parser.parse_args()

    t0 = time.time()
    results = asyncio.run(
        run_eval(
            Path(args.split),
            Path(args.skills_root),
            Path(args.output_dir),
            max_subgraphs=args.max_subgraphs,
            language=args.language,
            max_concurrent_chains=args.max_concurrent_chains,
            max_concurrent_skills=args.max_concurrent_skills,
        )
    )
    elapsed = time.time() - t0
    logger.info("Total eval time: %.1f minutes", elapsed / 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
