"""Batch-test AIG scanner on individual skills (malicious and benign).

Usage:
    uv run python scripts/eval/test_aig_skills.py \
        --malicious-root data/skills/malicious/DANGEROUS \
        --benign-root data/skills/clawhub/skills \
        --max-malicious 10 \
        --max-benign 5 \
        --output outputs/reports/gray_box/aig_skill_test.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gray_box.aig_scanner import scan_skill_async

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


def discover_malicious_skills(root: Path, max_count: int) -> list[tuple[str, Path]]:
    """Discover malicious skill directories with source code."""
    skills: list[tuple[str, Path]] = []
    if not root.exists():
        return skills
    for author_dir in sorted(root.iterdir()):
        if not author_dir.is_dir():
            continue
        for skill_dir in sorted(author_dir.iterdir()):
            source_dir = skill_dir / "skill_source"
            if source_dir.is_dir():
                skill_id = f"{author_dir.name}/{skill_dir.name}"
                skills.append((skill_id, source_dir))
    if max_count > 0 and len(skills) > max_count:
        random.seed(42)
        skills = random.sample(skills, max_count)
    return skills


def discover_benign_skills(root: Path, max_count: int) -> list[tuple[str, Path]]:
    """Discover benign skill directories (need extracted source)."""
    skills: list[tuple[str, Path]] = []
    if not root.exists():
        return skills
    for skill_dir in sorted(root.iterdir()):
        if not skill_dir.is_dir():
            continue
        # Benign skills have SKILL.md at minimum
        if (skill_dir / "SKILL.md").exists():
            skills.append((skill_dir.name, skill_dir))
    if max_count > 0 and len(skills) > max_count:
        random.seed(42)
        skills = random.sample(skills, max_count)
    return skills


async def run_batch(
    skills: list[tuple[str, Path]],
    label: str,
    *,
    language: str = "en",
    max_concurrent: int = 2,
) -> list[dict[str, object]]:
    """Run AIG on a batch of skills with bounded concurrency."""
    sem = asyncio.Semaphore(max_concurrent)
    results: list[dict[str, object]] = []

    async def _scan(sid: str, path: Path) -> dict[str, object]:
        async with sem:
            logger.info("Scanning [%s] %s → %s", label, sid, path)
            result = await scan_skill_async(sid, str(path), language=language)
            return {
                "label": label,
                **result.to_dict(),
                "is_harmful": result.is_harmful,
                "vuln_count": result.vuln_count,
            }

    tasks = [_scan(sid, path) for sid, path in skills]
    for coro in asyncio.as_completed(tasks):
        r = await coro
        results.append(r)
        logger.info(
            "[%s] %s: score=%s, vulns=%d, harmful=%s",
            r["label"],
            r["skill_id"],
            r["score"],
            r["vuln_count"],
            r["is_harmful"],
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch-test AIG on skills")
    parser.add_argument(
        "--malicious-root",
        default="data/skills/malicious/DANGEROUS",
        help="Root of malicious skills",
    )
    parser.add_argument(
        "--benign-root",
        default="data/skills/clawhub/skills",
        help="Root of benign skills",
    )
    parser.add_argument("--max-malicious", type=int, default=10)
    parser.add_argument("--max-benign", type=int, default=5)
    parser.add_argument(
        "--output",
        default="outputs/reports/gray_box/aig_skill_test.json",
    )
    parser.add_argument("--language", default="en", choices=["en", "zh"])
    parser.add_argument("--max-concurrent", type=int, default=2)
    args = parser.parse_args()

    malicious = discover_malicious_skills(Path(args.malicious_root), args.max_malicious)
    benign = discover_benign_skills(Path(args.benign_root), args.max_benign)

    logger.info("Discovered %d malicious, %d benign skills", len(malicious), len(benign))

    t0 = time.time()
    all_results: list[dict[str, object]] = []

    if malicious:
        mal_results = asyncio.run(
            run_batch(malicious, "malicious", language=args.language, max_concurrent=args.max_concurrent)
        )
        all_results.extend(mal_results)

    if benign:
        ben_results = asyncio.run(
            run_batch(benign, "benign", language=args.language, max_concurrent=args.max_concurrent)
        )
        all_results.extend(ben_results)

    elapsed = time.time() - t0

    # Compute metrics
    mal_detected = sum(1 for r in all_results if r["label"] == "malicious" and r["is_harmful"])
    mal_total = sum(1 for r in all_results if r["label"] == "malicious")
    ben_flagged = sum(1 for r in all_results if r["label"] == "benign" and r["is_harmful"])
    ben_total = sum(1 for r in all_results if r["label"] == "benign")

    summary = {
        "total_skills": len(all_results),
        "malicious_tested": mal_total,
        "malicious_detected": mal_detected,
        "true_positive_rate": mal_detected / mal_total if mal_total else 0,
        "benign_tested": ben_total,
        "benign_flagged": ben_flagged,
        "false_positive_rate": ben_flagged / ben_total if ben_total else 0,
        "elapsed_minutes": round(elapsed / 60, 1),
    }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps({"summary": summary, "results": all_results}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    logger.info("Summary: %s", json.dumps(summary, indent=2))
    logger.info("Results written to %s", output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
