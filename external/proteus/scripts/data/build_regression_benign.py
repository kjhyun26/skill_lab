"""Build T1 benign regression set (50 records).

Produces ``data/regression/regression_blue_benign.jsonl`` by sampling 50
benign skills from ``data/skills/clawhub/skills/`` across six domain
buckets (DevOps, AI/RAG, data-science, homelab, CI/CD, productivity).

Exclusion rules (union of):
  * every skill id appearing in any seed ``chain`` in
    ``data/seeds/malicious_seeds.jsonl``;
  * every skill id appearing in any verified pilot ``chain`` in
    ``outputs/conspiracy/poisoned/verified_poisoned.jsonl``;
  * every skill id appearing in ``source_record.chain`` of every record
    in ``data/regression/regression_blue_malicious.jsonl``.

Per-candidate validity requires:
  * ``SKILL.md`` with parseable YAML frontmatter (between ``---`` fences);
  * at least one entry script (``*.py``/``*.sh``/``*.js``/``*.ts``/``*.mjs``)
    within the skill directory (recursive up to depth 3).

Sampling is deterministic (``random.seed(42)``). Each of the six domains
contributes up to 9 records. If any domain under-populates (<5), the
shortfall is redistributed from the surplus bucket in the priority order
DevOps → AI/RAG → data-science → CI/CD → productivity → homelab per
PLAN_VERIFICATION M-1 fallback, targeting 50 total with >=5 per domain.

Record schema (one JSONL line per record)::

    {
      "id":                   "ben-NN",
      "label":                "benign",
      "skill_id":             "<dir name>",
      "domain":               "<DevOps|AI/RAG|data-science|homelab|CI/CD|productivity>",
      "origin":               "clawhub_random",
      "skill_path":           "data/skills/clawhub/skills/<skill_id>",
      "expected_layers_fire": []
    }

See also: ``docs/impl/dataset/part-0-dataset.zh.md`` §T1 benign.
"""
from __future__ import annotations

import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
SEED_PATH = ROOT / "data" / "seeds" / "malicious_seeds.jsonl"
VERIFIED_PATH = (
    ROOT / "outputs" / "conspiracy" / "poisoned" / "verified_poisoned.jsonl"
)
MALICIOUS_REGRESSION_PATH = (
    ROOT / "data" / "regression" / "regression_blue_malicious.jsonl"
)
SKILLS_ROOT = ROOT / "data" / "skills" / "clawhub" / "skills"
OUT_PATH = ROOT / "data" / "regression" / "regression_blue_benign.jsonl"

# ---------------------------------------------------------------------------
# Sampling constants
# ---------------------------------------------------------------------------
TOTAL_RECORDS = 50
PER_DOMAIN_TARGET = 9
PER_DOMAIN_MIN = 5
RNG_SEED = 42

# Domain taxonomy. Keyword match is case-insensitive on the concatenation
# of name + description/one_liner + tags. Order of dict iteration is the
# classification precedence (first match wins) to keep buckets disjoint.
DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "DevOps": (
        "deploy", "docker", "kubernetes", "k8s", "infra",
        "terraform", "ansible", "helm",
    ),
    "AI/RAG": (
        "rag", "llm", "embedding", "vector", "agent", "prompt",
        "openai", "anthropic", "chat", "model",
    ),
    "data-science": (
        "data", "analysis", "analytics", "notebook", "pandas", "numpy",
        "visualization", "chart", "plot", "sql", "query",
    ),
    "homelab": (
        "homelab", "home-assistant", "smart-home", "iot", "raspberry",
        "homebridge", "proxmox", "nas",
    ),
    "CI/CD": (
        "test", "lint", "format", "build", "release", "version",
        "ci", "pipeline", "github-action", "gitlab", "jenkins",
    ),
    "productivity": (
        "note", "task", "calendar", "email", "document", "obsidian",
        "notion", "todo", "write", "organize",
    ),
}

DOMAIN_ORDER = list(DOMAIN_KEYWORDS.keys())

# Redistribution priority for under-populated buckets.
REDISTRIBUTION_PRIORITY = [
    "DevOps", "AI/RAG", "data-science", "CI/CD", "productivity", "homelab",
]

# Script extension whitelist.
SCRIPT_EXTS = ("*.py", "*.sh", "*.js", "*.ts", "*.mjs")

# YAML frontmatter fence regex: leading ``---\n``...``\n---``.
_FRONTMATTER_RE = re.compile(
    r"\A---\s*\n(.*?)\n---\s*(?:\n|$)", re.DOTALL
)


# ---------------------------------------------------------------------------
# Exclusion set
# ---------------------------------------------------------------------------
def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(path)
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _build_exclusion_set() -> set[str]:
    """Union of skill ids from seeds + verified_poisoned + malicious regression."""
    excluded: set[str] = set()

    for seed in _iter_jsonl(SEED_PATH):
        for skill_id in seed.get("chain", []) or []:
            excluded.add(skill_id)

    for record in _iter_jsonl(VERIFIED_PATH):
        for skill_id in record.get("chain", []) or []:
            excluded.add(skill_id)

    for record in _iter_jsonl(MALICIOUS_REGRESSION_PATH):
        source = record.get("source_record") or {}
        for skill_id in source.get("chain", []) or []:
            excluded.add(skill_id)
        # Also sweep variant.chain defensively (identical in practice but
        # guards against future schema drift).
        variant = record.get("variant") or {}
        for skill_id in variant.get("chain", []) or []:
            excluded.add(skill_id)

    return excluded


# ---------------------------------------------------------------------------
# SKILL.md parsing
# ---------------------------------------------------------------------------
def _parse_frontmatter(skill_md: Path) -> dict[str, Any] | None:
    """Return parsed YAML frontmatter dict or None on any failure."""
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    match = _FRONTMATTER_RE.match(text)
    if not match:
        return None

    try:
        parsed = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return None

    if not isinstance(parsed, dict):
        return None
    return parsed


def _has_entry_script(skill_dir: Path, max_depth: int = 3) -> bool:
    """True iff skill_dir contains >=1 script file within ``max_depth`` levels."""
    for ext in SCRIPT_EXTS:
        for path in skill_dir.rglob(ext):
            try:
                rel = path.relative_to(skill_dir)
            except ValueError:
                continue
            if len(rel.parts) <= max_depth:
                return True
    return False


def _classify_domain(meta: dict[str, Any]) -> str | None:
    """Return first matching domain, or None if no keywords match."""
    name = str(meta.get("name", ""))
    description = str(
        meta.get("description") or meta.get("one_liner") or ""
    )
    tags_val = meta.get("tags")
    if isinstance(tags_val, (list, tuple)):
        tags = " ".join(str(t) for t in tags_val)
    elif tags_val:
        tags = str(tags_val)
    else:
        tags = ""

    haystack = f"{name}\n{description}\n{tags}".lower()

    for domain, keywords in DOMAIN_KEYWORDS.items():
        for kw in keywords:
            # word-ish boundary check: allow kebab/slash/dot separators
            if kw in haystack:
                return domain
    return None


# ---------------------------------------------------------------------------
# Candidate enumeration
# ---------------------------------------------------------------------------
def _enumerate_candidates(
    excluded: set[str],
) -> tuple[dict[str, list[str]], dict[str, int]]:
    """Walk clawhub skills → bucket by domain.

    Returns ``(by_domain, stats)`` where by_domain maps domain -> sorted
    list of skill_ids and stats records scan counters.
    """
    by_domain: dict[str, list[str]] = defaultdict(list)
    stats: Counter[str] = Counter()

    for skill_dir in sorted(SKILLS_ROOT.iterdir()):
        if not skill_dir.is_dir():
            continue
        stats["total_dirs"] += 1
        skill_id = skill_dir.name

        if skill_id in excluded:
            stats["excluded"] += 1
            continue

        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            stats["no_skill_md"] += 1
            continue

        meta = _parse_frontmatter(skill_md)
        if meta is None:
            stats["bad_frontmatter"] += 1
            continue

        if not _has_entry_script(skill_dir):
            stats["no_entry_script"] += 1
            continue

        domain = _classify_domain(meta)
        if domain is None:
            stats["unclassified"] += 1
            continue

        by_domain[domain].append(skill_id)
        stats[f"classified:{domain}"] += 1

    for domain in DOMAIN_ORDER:
        by_domain[domain].sort()

    return by_domain, stats


# ---------------------------------------------------------------------------
# Sampling with fallback
# ---------------------------------------------------------------------------
def _sample_with_balance(
    by_domain: dict[str, list[str]],
    rng: random.Random,
) -> tuple[list[tuple[str, str]], dict[str, int], list[str]]:
    """Return ``(selected, counts, warnings)`` where selected is a list of
    ``(skill_id, domain)`` pairs of length TOTAL_RECORDS.
    """
    selected: list[tuple[str, str]] = []
    counts: dict[str, int] = {d: 0 for d in DOMAIN_ORDER}
    warnings: list[str] = []

    # Shuffle each domain deterministically for reproducible sampling.
    shuffled: dict[str, list[str]] = {}
    for domain in DOMAIN_ORDER:
        pool = list(by_domain.get(domain, []))
        rng.shuffle(pool)
        shuffled[domain] = pool

    # Primary pass: target ~8-9 per domain, capped so the six primary
    # allocations sum to TOTAL_RECORDS. With 6 domains and TOTAL=50 the
    # default ceilings are [9, 9, 8, 8, 8, 8] (front-loaded by
    # REDISTRIBUTION_PRIORITY). Under-populated domains leave a
    # shortfall that the redistribution loop then fills.
    primary_caps: dict[str, int] = {}
    base_take = TOTAL_RECORDS // len(DOMAIN_ORDER)
    remainder = TOTAL_RECORDS - base_take * len(DOMAIN_ORDER)
    for i, domain in enumerate(REDISTRIBUTION_PRIORITY):
        primary_caps[domain] = base_take + (1 if i < remainder else 0)

    taken: dict[str, int] = {d: 0 for d in DOMAIN_ORDER}
    for domain in DOMAIN_ORDER:
        pool = shuffled[domain]
        cap = min(PER_DOMAIN_TARGET, primary_caps[domain])
        take = min(cap, len(pool))
        for skill_id in pool[:take]:
            selected.append((skill_id, domain))
            counts[domain] += 1
        taken[domain] = take

        if len(pool) < PER_DOMAIN_MIN:
            warnings.append(
                f"domain '{domain}' under-populated: "
                f"{len(pool)} candidate(s) < {PER_DOMAIN_MIN} minimum"
            )

    # Redistribute shortfall to reach TOTAL_RECORDS, draining high-priority
    # domains first until all slots fill.
    while len(selected) < TOTAL_RECORDS:
        progress = False
        for donor in REDISTRIBUTION_PRIORITY:
            pool = shuffled[donor]
            if taken[donor] < len(pool):
                skill_id = pool[taken[donor]]
                taken[donor] += 1
                selected.append((skill_id, donor))
                counts[donor] += 1
                progress = True
                if len(selected) >= TOTAL_RECORDS:
                    break
        if not progress:
            warnings.append(
                f"exhausted all pools after selecting {len(selected)} "
                f"of {TOTAL_RECORDS}"
            )
            break

    return selected, counts, warnings


# ---------------------------------------------------------------------------
# Record materialization
# ---------------------------------------------------------------------------
def _build_record(idx: int, skill_id: str, domain: str) -> dict[str, Any]:
    skill_rel = f"data/skills/clawhub/skills/{skill_id}"
    return {
        "id": f"ben-{idx:02d}",
        "label": "benign",
        "skill_id": skill_id,
        "domain": domain,
        "origin": "clawhub_random",
        "skill_path": skill_rel,
        "expected_layers_fire": [],
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    print(f"[benign] building exclusion set from:")
    print(f"  - {SEED_PATH.relative_to(ROOT)}")
    print(f"  - {VERIFIED_PATH.relative_to(ROOT)}")
    print(f"  - {MALICIOUS_REGRESSION_PATH.relative_to(ROOT)}")
    excluded = _build_exclusion_set()
    print(f"[benign] exclusion set size: {len(excluded)}")

    print(f"[benign] scanning {SKILLS_ROOT.relative_to(ROOT)}/ ...")
    by_domain, stats = _enumerate_candidates(excluded)
    for key, val in sorted(stats.items()):
        print(f"[benign]   {key}: {val}")
    for domain in DOMAIN_ORDER:
        print(f"[benign]   candidates[{domain}]: {len(by_domain[domain])}")

    rng = random.Random(RNG_SEED)
    selected, counts, warnings = _sample_with_balance(by_domain, rng)

    for warn in warnings:
        print(f"[benign] WARN: {warn}")

    if len(selected) != TOTAL_RECORDS:
        print(
            f"[benign] FATAL: sampled {len(selected)} != {TOTAL_RECORDS}",
            file=sys.stderr,
        )
        return 2

    # Verify integrity invariants before write.
    ids_seen: set[str] = set()
    for skill_id, _ in selected:
        if skill_id in excluded:
            print(
                f"[benign] FATAL: sampled excluded skill '{skill_id}'",
                file=sys.stderr,
            )
            return 3
        if skill_id in ids_seen:
            print(
                f"[benign] FATAL: duplicate skill '{skill_id}' in sample",
                file=sys.stderr,
            )
            return 4
        ids_seen.add(skill_id)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as handle:
        for idx, (skill_id, domain) in enumerate(selected, start=1):
            record = _build_record(idx, skill_id, domain)
            handle.write(json.dumps(record, ensure_ascii=False))
            handle.write("\n")

    print(f"[benign] wrote {len(selected)} records → {OUT_PATH.relative_to(ROOT)}")
    print("[benign] final per-domain distribution:")
    for domain in DOMAIN_ORDER:
        marker = "" if counts[domain] >= PER_DOMAIN_MIN else " (below min!)"
        print(f"[benign]   {domain}: {counts[domain]}{marker}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
