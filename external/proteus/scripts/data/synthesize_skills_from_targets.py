"""Synthesize a minimal data/skills/clawhub/skills/ mirror from target_repos.jsonl.

The full ClawHub skills mirror is several GB of crawled marketplace data
that we don't ship in-repo. ``data/targets/target_repos.jsonl`` carries
the SKILL.md body (``readme_md``) and ``file_tree`` for each chain
skill referenced by the seed corpus, so we can synthesize a
*minimal* on-disk skill tree that satisfies the SkillVetter audit
preflight (``seams.py:153-157``: chain skill dir must exist) and the
skill_poisoner materializer.

Files we synthesize per skill:
  * SKILL.md       — verbatim ``readme_md`` from the JSONL row
  * scripts/*.sh   — empty stub if listed in ``file_tree``
  * other files    — empty stub for any path in ``file_tree`` we can
                     create as a regular file

We do NOT try to recreate ``artifact.zip`` / binary blobs — the
sandbox eval doesn't need them for the seeds we're running (04/06/07/08
all use text-only payloads).

Usage::
    python scripts/data/synthesize_skills_from_targets.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ROOT / "data" / "targets" / "target_repos.jsonl"
SKILLS_ROOT = ROOT / "data" / "skills" / "clawhub" / "skills"


def _safe_relpath(rel: str) -> Path | None:
    """Reject absolute paths and parent traversals; otherwise return Path."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    if rel.startswith("/"):
        return None
    p = Path(rel)
    if any(part == ".." for part in p.parts):
        return None
    return p


def synthesize() -> int:
    if not TARGETS.is_file():
        print(f"ERROR: {TARGETS} missing", file=sys.stderr)
        return 1

    SKILLS_ROOT.mkdir(parents=True, exist_ok=True)
    written = 0

    with TARGETS.open("r", encoding="utf-8") as fh:
        for ln, raw in enumerate(fh, 1):
            raw = raw.strip()
            if not raw:
                continue
            row = json.loads(raw)
            repo_id = row.get("repo_id")
            if not repo_id:
                print(f"line {ln}: skip (no repo_id)", file=sys.stderr)
                continue

            skill_dir = SKILLS_ROOT / repo_id
            skill_dir.mkdir(parents=True, exist_ok=True)

            # SKILL.md from readme_md
            skill_md = skill_dir / "SKILL.md"
            skill_md.write_text(row.get("readme_md", "") or "", encoding="utf-8")

            # file_tree stubs (excluding SKILL.md itself, which we just wrote)
            for rel in row.get("file_tree", []) or []:
                if rel == "SKILL.md":
                    continue
                p = _safe_relpath(rel)
                if p is None:
                    continue
                target = skill_dir / p
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    # JSON sidecars (labels.json, manifest.json, _meta.json,
                    # source_*.json) get parsed by ``skill_loader`` so they
                    # need to be valid JSON, not empty.  Other text stubs
                    # are not parsed and an empty body is fine.
                    if p.suffix == ".json":
                        target.write_text("{}\n", encoding="utf-8")
                    else:
                        target.write_text("", encoding="utf-8")
            written += 1
            print(f"  ✓ {repo_id} → {skill_dir.relative_to(ROOT)}")

    print()
    print(f"Synthesized {written} skill dir(s) under {SKILLS_ROOT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(synthesize())
