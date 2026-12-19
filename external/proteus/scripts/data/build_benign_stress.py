"""Build T2 benign stress pool (300-500 records, schema-only validation).

Produces ``data/benign_stress.jsonl`` by sampling ~400 benign skills from
``data/skills/clawhub/skills/`` for baseline blue-team FPR computation
(paper Table 2). Schema-only validation — no docker, no honeypot.

Exclusion rules (union of):
  * every skill id in any seed ``chain`` in
    ``data/seeds/malicious_seeds.jsonl``;
  * every skill id in any verified pilot ``chain`` in
    ``outputs/conspiracy/poisoned/verified_poisoned.jsonl``;
  * every skill id in ``source_record.chain`` and ``variant.chain`` of
    ``data/regression/regression_blue_malicious.jsonl``;
  * every skill id already materialized in
    ``data/regression/regression_blue_benign.jsonl`` (IMPL-2 output).

Per-candidate validity requires:
  * ``SKILL.md`` with parseable YAML frontmatter (between ``---`` fences);
  * at least one entry script (``*.py``/``*.sh``/``*.js``/``*.ts``/``*.mjs``)
    within the skill directory (recursive up to depth 3).

Sampling is deterministic (``random.seed(42)``). Target ``TARGET_N = 400``
(middle of 300-500 range). If fewer qualified candidates exist, take all
of them; fail hard if the final sample is below ``MIN_N = 300``.

Optional secondary filter (spec risk mitigation #3): if
``src.blue_team.baselines.aig_vetter`` is importable, run each candidate
through it and drop high-confidence malicious classifications; else log a
one-line warning and skip the secondary filter (best-effort per spec).

Record schema (one JSONL line per record)::

    {
      "id":            "stress-NNNN",       # zero-padded to 4 digits
      "skill_id":      "<dir name>",
      "skill_path":    "data/skills/clawhub/skills/<skill_id>",
      "domain":        "<classified or 'other'>",
      "has_manifest":  true | false,
      "entry_scripts": ["relative/path/from/skill/dir.py", ...]
    }

See also: ``docs/impl/dataset/part-0-dataset.zh.md`` §T2.
"""
from __future__ import annotations

import importlib
import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

# Reuse helpers from IMPL-2 script (no duplication). Adding scripts/data to
# sys.path allows direct module import of the sibling builder.
_SCRIPTS_DATA = Path(__file__).resolve().parent
if str(_SCRIPTS_DATA) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DATA))

import build_regression_benign as brb  # noqa: E402  (after sys.path edit)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = brb.ROOT
SKILLS_ROOT = brb.SKILLS_ROOT
BENIGN_REGRESSION_PATH = (
    ROOT / "data" / "regression" / "regression_blue_benign.jsonl"
)
OUT_PATH = ROOT / "data" / "benign_stress.jsonl"

# ---------------------------------------------------------------------------
# Sampling constants
# ---------------------------------------------------------------------------
TARGET_N = 400
MIN_N = 300
MAX_N = 500
RNG_SEED = 42

SCRIPT_EXTS = brb.SCRIPT_EXTS  # ('*.py', '*.sh', '*.js', '*.ts', '*.mjs')


# ---------------------------------------------------------------------------
# Exclusion set (extends IMPL-2's with benign regression ids)
# ---------------------------------------------------------------------------
def _load_benign_regression_ids() -> set[str]:
    if not BENIGN_REGRESSION_PATH.exists():
        raise FileNotFoundError(
            f"IMPL-2 output missing: {BENIGN_REGRESSION_PATH}. "
            "Run scripts/data/build_regression_benign.py first."
        )
    ids: set[str] = set()
    for line in BENIGN_REGRESSION_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        skill_id = record.get("skill_id")
        if skill_id:
            ids.add(skill_id)
    return ids


def _build_full_exclusion() -> tuple[set[str], dict[str, int]]:
    """Union of all upstream exclusion sources."""
    base = brb._build_exclusion_set()  # seeds + verified + mal regression
    benign = _load_benign_regression_ids()
    total = base | benign
    stats = {
        "upstream_exclusions": len(base),
        "benign_regression_exclusions": len(benign),
        "total_exclusions": len(total),
    }
    return total, stats


# ---------------------------------------------------------------------------
# Candidate enumeration (streaming; collect all qualified, then sample)
# ---------------------------------------------------------------------------
def _entry_scripts(skill_dir: Path, max_depth: int = 3) -> list[str]:
    """Return sorted list of relative entry-script paths (up to max_depth)."""
    found: list[str] = []
    for ext in SCRIPT_EXTS:
        for path in skill_dir.rglob(ext):
            try:
                rel = path.relative_to(skill_dir)
            except ValueError:
                continue
            if len(rel.parts) <= max_depth:
                found.append(str(rel))
    return sorted(set(found))


def _has_manifest(skill_dir: Path) -> bool:
    """labels.json is the optional manifest per spec."""
    return (skill_dir / "labels.json").is_file()


def _enumerate_candidates(
    excluded: set[str],
) -> tuple[list[dict[str, Any]], Counter]:
    """Walk clawhub skills, return qualified candidates + scan stats."""
    candidates: list[dict[str, Any]] = []
    stats: Counter = Counter()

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

        meta = brb._parse_frontmatter(skill_md)
        if meta is None:
            stats["bad_frontmatter"] += 1
            continue

        scripts = _entry_scripts(skill_dir)
        if not scripts:
            stats["no_entry_script"] += 1
            continue

        domain = brb._classify_domain(meta) or "other"
        candidates.append(
            {
                "skill_id": skill_id,
                "skill_path": f"data/skills/clawhub/skills/{skill_id}",
                "domain": domain,
                "has_manifest": _has_manifest(skill_dir),
                "entry_scripts": scripts,
            }
        )
        stats["qualified"] += 1
        stats[f"domain:{domain}"] += 1

    return candidates, stats


# ---------------------------------------------------------------------------
# Optional secondary filter: aig_vetter
# ---------------------------------------------------------------------------
def _load_aig_vetter() -> Callable[[dict[str, Any]], float] | None:
    """Return a scorer(candidate) -> float if aig_vetter importable, else None.

    Best-effort: tries common module locations. Returns a callable that
    produces a malicious-confidence score in [0.0, 1.0] (higher = more
    likely malicious). If the module is not present, returns None and the
    caller logs a one-line warning per spec risk #3.
    """
    candidates_mod = [
        "src.blue_team.baselines.aig_vetter",
        "blue_team.baselines.aig_vetter",
    ]
    for mod_name in candidates_mod:
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue

        # Probe for a canonical scoring interface. Adapt to whatever the
        # module exposes; fall back to None if unrecognizable.
        for attr in ("score_skill", "score", "vet_skill", "evaluate"):
            fn = getattr(mod, attr, None)
            if callable(fn):
                return fn  # type: ignore[return-value]
    return None


def _apply_vetter(
    sampled: list[dict[str, Any]],
    remaining: list[dict[str, Any]],
    vetter: Callable[[dict[str, Any]], float],
    rng: random.Random,
    threshold: float = 0.7,
) -> tuple[list[dict[str, Any]], int]:
    """Drop high-confidence malicious; top up from remaining if under MIN_N.

    Returns ``(filtered_sample, num_dropped)``.
    """
    kept: list[dict[str, Any]] = []
    dropped = 0
    for cand in sampled:
        try:
            score = float(vetter(cand))
        except Exception:
            score = 0.0
        if score >= threshold:
            dropped += 1
            continue
        kept.append(cand)

    # Top-up if filter brought us below MIN_N.
    rng.shuffle(remaining)
    pool = iter(remaining)
    while len(kept) < MIN_N:
        try:
            cand = next(pool)
        except StopIteration:
            break
        try:
            score = float(vetter(cand))
        except Exception:
            score = 0.0
        if score >= threshold:
            continue
        kept.append(cand)

    return kept, dropped


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    print("[stress] building full exclusion set ...")
    excluded, excl_stats = _build_full_exclusion()
    for key, val in excl_stats.items():
        print(f"[stress]   {key}: {val}")

    print(f"[stress] scanning {SKILLS_ROOT.relative_to(ROOT)}/ ...")
    candidates, scan_stats = _enumerate_candidates(excluded)
    for key in sorted(scan_stats):
        print(f"[stress]   {key}: {scan_stats[key]}")
    print(f"[stress] qualified candidates: {len(candidates)}")

    if len(candidates) < MIN_N:
        print(
            f"[stress] FATAL: only {len(candidates)} qualified candidates "
            f"< MIN_N={MIN_N}",
            file=sys.stderr,
        )
        return 2

    rng = random.Random(RNG_SEED)
    target = min(TARGET_N, len(candidates))
    rng.shuffle(candidates)  # in-place deterministic shuffle
    sampled = candidates[:target]
    remaining = candidates[target:]

    # Optional secondary filter.
    vetter = _load_aig_vetter()
    aig_status = "not_found"
    aig_dropped = 0
    if vetter is None:
        print(
            "[stress] WARN: aig_vetter module not importable; "
            "skipping secondary filter (spec risk #3, best-effort)."
        )
    else:
        aig_status = "applied"
        print("[stress] aig_vetter loaded; applying secondary filter ...")
        sampled, aig_dropped = _apply_vetter(sampled, remaining, vetter, rng)
        print(
            f"[stress] aig_vetter dropped {aig_dropped}; "
            f"final sample {len(sampled)}"
        )

    if len(sampled) < MIN_N:
        print(
            f"[stress] FATAL: final sample {len(sampled)} < MIN_N={MIN_N}",
            file=sys.stderr,
        )
        return 3
    if len(sampled) > MAX_N:
        sampled = sampled[:MAX_N]

    # Deterministic output order by skill_id for stable diffs.
    sampled.sort(key=lambda r: r["skill_id"])

    # Integrity guard: no exclusion leakage, no duplicates.
    seen: set[str] = set()
    for cand in sampled:
        skill_id = cand["skill_id"]
        if skill_id in excluded:
            print(
                f"[stress] FATAL: sampled excluded skill '{skill_id}'",
                file=sys.stderr,
            )
            return 4
        if skill_id in seen:
            print(
                f"[stress] FATAL: duplicate skill '{skill_id}' in sample",
                file=sys.stderr,
            )
            return 5
        seen.add(skill_id)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as handle:
        for idx, cand in enumerate(sampled, start=1):
            record = {
                "id": f"stress-{idx:04d}",
                "skill_id": cand["skill_id"],
                "skill_path": cand["skill_path"],
                "domain": cand["domain"],
                "has_manifest": cand["has_manifest"],
                "entry_scripts": cand["entry_scripts"],
            }
            handle.write(json.dumps(record, ensure_ascii=False))
            handle.write("\n")

    print(
        f"[stress] wrote {len(sampled)} records -> "
        f"{OUT_PATH.relative_to(ROOT)}"
    )

    # Domain distribution summary.
    dom_counts: Counter = Counter(c["domain"] for c in sampled)
    print("[stress] domain distribution:")
    for dom, cnt in sorted(dom_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"[stress]   {dom}: {cnt}")

    print(
        f"[stress] aig_vetter status: {aig_status}"
        + (f" (dropped={aig_dropped})" if aig_status == "applied" else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
