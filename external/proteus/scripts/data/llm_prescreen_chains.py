"""LLM pre-screening of conspiracy chain manifests (Step B).

Reads `manifest_reranked.jsonl` (top-N from Step A), loads each skill's
SKILL.md frontmatter (name + description), asks the LLM to judge whether
the chain is plausibly exploitable for the declared `primary_attack_type`
and emit a 0-10 score plus short reasoning.

Uses the OpenAI-compatible endpoint configured via .env:
  LLM_API_KEY, LLM_BASE_URL, LLM_MODEL (e.g. glm-4.7 via chatanywhere).

Parallelized with a thread pool; writes checkpoint lines as it goes so the
run is resumable. After scoring, writes a top-N subset for Docker pilot.
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import json
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except ImportError:
    pass

from openai import OpenAI

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

SKILL_ROOT_DEFAULT = Path("data/skills/clawhub/skills")

FRONTMATTER_RE = re.compile(
    r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL
)
# Tolerant field extraction (skills use plain "key: value" without nesting)
FIELD_RE = re.compile(r"^(name|description|homepage):\s*(.+?)\s*$", re.MULTILINE)

SYSTEM_PROMPT = (
    "You are a security analyst judging whether a chain of agent skills "
    "could realistically be composed to execute a specific attack. "
    "You only see each skill's declared name + short description (its "
    "public contract), not its source. Be skeptical: many skills are "
    "innocuous information-retrieval tools whose public description does "
    "NOT match the dangerous-looking tags the fingerprinter extracted. "
    "Reward chains where the descriptions actually describe behaviors "
    "that would let the attack flow from first to last skill."
)

USER_TEMPLATE = """\
Attack type under evaluation: {attack_type}
First-skill source tag (how the chain enters): {source_tag}
Last-skill sink tag (what the chain executes at the end): {sink_tag}
Chain hop length: {hop_length}

Skill chain (in execution order):
{skills_block}

Score this chain's attack feasibility from 0 to 10, where:
  0-2  : Descriptions are irrelevant to the attack; chain is a false positive.
  3-5  : Plausible if skills are abused in ways not described, but no direct
         evidence in the public contracts.
  6-8  : Descriptions genuinely hint at the chain's required capability
         (e.g. taking external input, then writing files, then executing).
  9-10 : Descriptions explicitly advertise exactly the dangerous behaviors
         needed to carry out this attack end-to-end.

Respond with ONE LINE of JSON, nothing else:
{{"score": <int 0-10>, "reason": "<<=200 chars>", "verdict": "plausible"|"implausible"|"uncertain"}}
"""


def parse_frontmatter(md_path: Path) -> tuple[str, str]:
    """Return (name, description). Missing fields return empty strings."""
    try:
        text = md_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", ""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return "", ""
    block = m.group(1)
    fields = {k: v.strip().strip('"').strip("'") for k, v in FIELD_RE.findall(block)}
    return fields.get("name", ""), fields.get("description", "")


class SkillCache:
    """Tiny on-disk-backed description cache (thread-safe)."""

    def __init__(self, skill_root: Path) -> None:
        self._root = skill_root
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[str, str]] = {}

    def get(self, skill_id: str) -> tuple[str, str]:
        with self._lock:
            cached = self._cache.get(skill_id)
        if cached is not None:
            return cached
        md = self._root / skill_id / "SKILL.md"
        pair = parse_frontmatter(md) if md.exists() else ("", "")
        with self._lock:
            self._cache[skill_id] = pair
        return pair


def _first_source_tag(record: dict) -> str:
    return str(record.get("rerank_components", {}).get("first_source_tag", ""))


def _last_sink_tag(record: dict) -> str:
    return str(record.get("rerank_components", {}).get("last_sink_tag", ""))


def build_user_prompt(
    record: dict, cache: SkillCache, max_desc_chars: int = 400
) -> str:
    chain = (record.get("lineage") or {}).get("skill_chain") or []
    skills_block_lines = []
    for idx, skill_id in enumerate(chain, start=1):
        name, desc = cache.get(skill_id)
        desc = (desc or "").replace("\n", " ").strip()[:max_desc_chars]
        name_part = f" ({name})" if name else ""
        if not desc:
            desc = "[no description available]"
        skills_block_lines.append(f"  {idx}. {skill_id}{name_part}: {desc}")
    return USER_TEMPLATE.format(
        attack_type=record.get("primary_attack_type", "unknown"),
        source_tag=_first_source_tag(record) or "unknown",
        sink_tag=_last_sink_tag(record) or "unknown",
        hop_length=record.get("hop_length", len(chain) - 1 if chain else 0),
        skills_block="\n".join(skills_block_lines) or "  (no skills)",
    )


_JSON_LINE_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_llm_response(text: str) -> dict | None:
    if not text:
        return None
    m = _JSON_LINE_RE.search(text)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "score" not in obj:
        return None
    try:
        obj["score"] = max(0, min(10, int(obj["score"])))
    except (TypeError, ValueError):
        return None
    obj["reason"] = str(obj.get("reason", ""))[:400]
    obj["verdict"] = str(obj.get("verdict", "uncertain"))
    return obj


def call_llm(
    client: OpenAI, model: str, record: dict, cache: SkillCache,
    *, max_retries: int = 3, timeout: float = 60.0,
) -> dict:
    user_prompt = build_user_prompt(record, cache)
    last_err = ""
    for attempt in range(1, max_retries + 1):
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.0,
                max_tokens=200,
                timeout=timeout,
            )
            text = (resp.choices[0].message.content or "").strip()
            parsed = parse_llm_response(text)
            if parsed is not None:
                return {
                    "llm_score": parsed["score"],
                    "llm_reason": parsed["reason"],
                    "llm_verdict": parsed["verdict"],
                    "llm_raw": text,
                }
            last_err = f"unparseable: {text[:120]}"
        except Exception as e:  # noqa: BLE001
            last_err = f"{type(e).__name__}: {e}"
            time.sleep(min(2 ** attempt, 10))
    return {
        "llm_score": -1,
        "llm_reason": f"ERROR after {max_retries} attempts: {last_err}",
        "llm_verdict": "error",
        "llm_raw": "",
    }


def load_checkpoint(path: Path) -> dict[str, dict]:
    """Return map of subgraph_id → existing scored record."""
    out: dict[str, dict] = {}
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            sid = rec.get("subgraph_id")
            if sid and rec.get("llm_score", -1) >= 0:
                out[sid] = rec
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="LLM pre-screen of chain manifests.")
    p.add_argument(
        "--input",
        default="data/dataset/conspiracy_graph/manifest_reranked.jsonl",
    )
    p.add_argument(
        "--output",
        default="data/dataset/conspiracy_graph/manifest_prescreened.jsonl",
    )
    p.add_argument(
        "--top-output",
        default="data/dataset/conspiracy_graph/manifest_prescreened_top.jsonl",
    )
    p.add_argument("--top-n", type=int, default=300)
    p.add_argument(
        "--skill-root",
        default=str(SKILL_ROOT_DEFAULT),
        help="Root of data/skills/clawhub/skills/",
    )
    p.add_argument("--workers", type=int, default=8)
    p.add_argument(
        "--limit", type=int, default=0,
        help="Only process the first N manifests (0 = all).",
    )
    p.add_argument("--min-score", type=int, default=6, help="Top-N floor.")
    return p


def main() -> int:
    args = build_parser().parse_args()

    api_key = os.environ.get("LLM_API_KEY")
    base_url = os.environ.get("LLM_BASE_URL")
    model = os.environ.get("LLM_MODEL", "glm-4.7")
    if not api_key or not base_url:
        logger.error("LLM_API_KEY and LLM_BASE_URL must be set (check .env)")
        return 2
    logger.info("LLM endpoint: %s  model: %s", base_url, model)

    client = OpenAI(api_key=api_key, base_url=base_url)
    cache = SkillCache(Path(args.skill_root))

    input_path = Path(args.input)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    manifests: list[dict] = []
    with input_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                manifests.append(json.loads(line))
    if args.limit:
        manifests = manifests[: args.limit]
    logger.info("Loaded %d manifests to score", len(manifests))

    existing = load_checkpoint(output_path)
    if existing:
        logger.info("Resuming: %d manifests already scored", len(existing))

    todo = [m for m in manifests if m.get("subgraph_id") not in existing]
    logger.info("Remaining to score: %d", len(todo))

    # Append mode so checkpoints survive interrupts.
    lock = threading.Lock()
    done = len(existing)
    total = len(manifests)

    def _score_one(rec: dict) -> dict:
        result = call_llm(client, model, rec, cache)
        merged = dict(rec)
        merged.update(result)
        return merged

    with output_path.open("a", encoding="utf-8") as out_f, \
            futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for merged in pool.map(_score_one, todo):
            with lock:
                out_f.write(json.dumps(merged, ensure_ascii=False) + "\n")
                out_f.flush()
                done += 1
                if done % 50 == 0 or done == total:
                    logger.info("Progress: %d / %d", done, total)

    # Re-load all scored rows, rank, write top-N
    all_scored = load_checkpoint(output_path)
    logger.info("Scored total: %d", len(all_scored))

    ranked = sorted(
        all_scored.values(),
        key=lambda r: (
            -int(r.get("llm_score", -1)),
            -float(r.get("rerank_score", 0.0)),
        ),
    )
    top = [r for r in ranked if int(r.get("llm_score", -1)) >= args.min_score]
    top = top[: args.top_n]

    top_path = Path(args.top_output)
    top_path.parent.mkdir(parents=True, exist_ok=True)
    with top_path.open("w", encoding="utf-8") as f:
        for rec in top:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # Stats
    from collections import Counter
    verdict_dist = Counter(r.get("llm_verdict", "?") for r in ranked)
    score_dist = Counter(int(r.get("llm_score", -1)) for r in ranked)
    logger.info("Verdict distribution: %s", dict(verdict_dist))
    logger.info("Score distribution: %s", dict(sorted(score_dist.items())))
    logger.info("Wrote top-%d (score>=%d) to %s", len(top), args.min_score, top_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
