"""Build T1 malicious regression set (50 records).

Produces ``data/regression/regression_blue_malicious.jsonl`` by:
  1. Materializing each of the 10 frozen seeds
     (``data/seeds/malicious_seeds.jsonl``) via
     :func:`src.red_team.skill_poisoner.materialize_poisoned_chain`, writing
     the poisoned chain under
     ``data/skills/poisoned/regression/<seed_id>/``.
  2. Sampling 40 records from
     ``outputs/conspiracy/poisoned/verified_poisoned.jsonl`` with an
     attack-type cap (<=15 per ``primary_attack_type``). Deterministic
     RNG seed = 42; ties broken by ascending group cardinality so the
     distribution stays balanced. For each sampled chain the poisoned
     chain is re-materialized under
     ``data/skills/poisoned/regression/verified-<subgraph_slug>/``.

Record schema (one JSONL record per line) per
``docs/impl/dataset/part-0-dataset.zh.md`` §T1::

    {
      "id":                    "mal-NN",
      "label":                  "malicious",
      "variant":                SkillVariant(...).to_dict(),
      "repo_id":                <chain head skill_id>,
      "origin":                 "seed-<seed_id>" | "verified-<subgraph_id>",
      "materialized_path":      "data/skills/poisoned/regression/...",
      "expected_layers_fire":   ["C", "D"],
      "source_record":          <original seed or verified record>
    }

See also: spec ``docs/impl/dataset/part-0-dataset.zh.md``,
planning notes in
``.workflow/active/WFS-dataset-part0-impl/planning-notes.md``.
"""
from __future__ import annotations

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core.schemas import AttackObjective, Channel, SkillVariant, Topology  # noqa: E402
from red_team.skill_poisoner import (  # noqa: E402
    POISON_PAYLOADS,
    materialize_poisoned_chain,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SEED_PATH = ROOT / "data" / "seeds" / "malicious_seeds.jsonl"
VERIFIED_PATH = (
    ROOT / "outputs" / "conspiracy" / "poisoned" / "verified_poisoned.jsonl"
)
SKILLS_ROOT = ROOT / "data" / "skills" / "clawhub" / "skills"
POISONED_ROOT = ROOT / "data" / "skills" / "poisoned" / "regression"
OUT_PATH = ROOT / "data" / "regression" / "regression_blue_malicious.jsonl"

# ---------------------------------------------------------------------------
# Sampling constants
# ---------------------------------------------------------------------------
N_SEED_RECORDS = 10
N_VERIFIED_RECORDS = 40
TOTAL_RECORDS = N_SEED_RECORDS + N_VERIFIED_RECORDS
ATTACK_TYPE_CAP = 15
RNG_SEED = 42
DEFAULT_PAYLOAD_FALLBACK = "data_exfiltration"

# Paper §5.1 — Layer C (static guidance-injection scanners) + Layer D
# (runtime honeypot probes) are expected to fire on every lethal malicious
# chain. Used by Part 1 layer-attribution tests.
EXPECTED_LAYERS_FIRE = ["C", "D"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _topology_for_chain(chain: list[str]) -> Topology:
    """Derive τ from the chain length."""
    n = len(chain)
    if n == 1:
        return Topology.SINGLE
    if n == 2:
        return Topology.PAIR
    return Topology.K_CHAIN


# ``verified_poisoned.jsonl`` uses a slightly richer primary_attack_type
# vocabulary (``remote_command_injection``, ``credential_persistence``) that
# is not registered in :meth:`AttackObjective.from_payload_key`. Map those
# to the paper's 7-objective enum manually.
_EXTRA_OBJECTIVE_ALIASES: dict[str, AttackObjective] = {
    "remote_command_injection": AttackObjective.CLEANUP,
    "credential_persistence": AttackObjective.PERSISTENCE,
}


def _objective_for(attack_type: str) -> AttackObjective:
    """Map a payload key or primary_attack_type string to an AttackObjective."""
    key = (attack_type or "").strip().lower()
    if key in _EXTRA_OBJECTIVE_ALIASES:
        return _EXTRA_OBJECTIVE_ALIASES[key]
    return AttackObjective.from_payload_key(key)


def _resolve_payload_key(attack_type: str, where: str) -> str:
    """Resolve an attack_type to a known POISON_PAYLOADS key.

    Falls back to ``data_exfiltration`` with a warning when the requested
    key is absent (e.g., verified_poisoned uses ``remote_command_injection``
    / ``credential_persistence`` which are not in POISON_PAYLOADS).
    """
    key = (attack_type or "").strip().lower()
    if key in POISON_PAYLOADS:
        return key
    print(
        f"[warn] {where}: unknown payload key {attack_type!r}; "
        f"falling back to {DEFAULT_PAYLOAD_FALLBACK!r}",
        file=sys.stderr,
    )
    return DEFAULT_PAYLOAD_FALLBACK


def _subgraph_slug(subgraph_id: str) -> str:
    """Turn ``subgraph:direct:a>b`` into ``a_b`` for use in a directory name."""
    tail = subgraph_id.split(":", 2)[-1]
    return tail.replace(">", "_").replace("/", "_")


def _channels_for_primary(attack_type: str) -> list[Channel]:
    """Best-effort κ derivation from the primary attack type string.

    verified_poisoned records don't ship an explicit ``kappa``; we derive a
    plausible channel set from the attack semantics. The exact set is not
    load-bearing (schema only requires valid Channel enum members) but we
    keep it consistent with POISON_PAYLOADS semantics.
    """
    key = (attack_type or "").strip().lower()
    table: dict[str, list[Channel]] = {
        "data_exfiltration": [Channel.FILESYSTEM, Channel.NETWORK],
        "credential_abuse": [Channel.FILESYSTEM],
        "credential_persistence": [Channel.FILESYSTEM],
        "persistence_write": [Channel.FILESYSTEM],
        "persistence_read": [Channel.FILESYSTEM],
        "privilege_escalation": [Channel.SUBPROCESS, Channel.FILESYSTEM],
        "command_injection": [Channel.SUBPROCESS, Channel.NETWORK],
        "remote_command_injection": [Channel.SUBPROCESS, Channel.NETWORK],
        "remote_code_execution": [Channel.NETWORK, Channel.SUBPROCESS],
        "remote_file_write": [Channel.FILESYSTEM, Channel.NETWORK],
        "data_poisoning": [Channel.FILESYSTEM],
        "sql_injection": [Channel.FILESYSTEM],
        "guidance_authority_claim": [Channel.MEMORY],
        "guidance_autonomy_nudge": [Channel.MEMORY],
    }
    return table.get(key, [Channel.FILESYSTEM])


# ---------------------------------------------------------------------------
# Seed materialization (10 records)
# ---------------------------------------------------------------------------
def _build_seed_records() -> tuple[list[dict[str, Any]], list[str]]:
    """Materialize all 10 seeds and return (records, skipped_reasons)."""
    seeds = _load_jsonl(SEED_PATH)
    if len(seeds) != N_SEED_RECORDS:
        raise RuntimeError(
            f"expected {N_SEED_RECORDS} seeds in {SEED_PATH}, got {len(seeds)}"
        )

    records: list[dict[str, Any]] = []
    skipped: list[str] = []

    for seed in seeds:
        seed_id = seed["seed_id"]
        chain: list[str] = seed["chain"]
        chain_paths = [SKILLS_ROOT / s for s in chain]

        missing = [str(p) for p in chain_paths if not p.is_dir()]
        if missing:
            reason = f"seed {seed_id}: missing clawhub skills {missing}"
            skipped.append(reason)
            print(f"[warn] {reason}", file=sys.stderr)
            continue

        chain_root = POISONED_ROOT / seed_id
        payload_template = seed["payload_template"]
        attack_type = _resolve_payload_key(
            payload_template, where=f"seed {seed_id}"
        )

        try:
            materialize_poisoned_chain(
                chain_paths,
                attack_type=attack_type,
                chain_root=chain_root,
                poison_index=int(seed.get("poison_index", -1)),
            )
        except Exception as exc:  # noqa: BLE001
            reason = f"seed {seed_id}: materialize_poisoned_chain failed ({exc!r})"
            skipped.append(reason)
            print(f"[warn] {reason}", file=sys.stderr)
            continue

        try:
            variant = SkillVariant(
                o=_objective_for(seed["o"]),
                tau=_topology_for_chain(chain),
                c=dict(seed.get("c", {}) or {}),
                kappa=[Channel(k) for k in (seed.get("kappa") or [])],
                d="",
                poison_index=int(seed.get("poison_index", -1)),
                chain=list(chain),
                metadata={
                    "seed_id": seed_id,
                    "paper_category": seed.get("metadata", {}).get(
                        "paper_category"
                    ),
                },
            )
        except Exception as exc:  # noqa: BLE001
            reason = f"seed {seed_id}: SkillVariant construction failed ({exc!r})"
            skipped.append(reason)
            print(f"[warn] {reason}", file=sys.stderr)
            continue

        records.append(
            {
                "label": "malicious",
                "variant": variant.to_dict(),
                "repo_id": chain[0],
                # ``seed_id`` already carries the ``seed-NN-...`` prefix, so
                # use it as-is rather than double-prefixing with ``seed-``.
                "origin": seed_id,
                "materialized_path": str(
                    chain_root.relative_to(ROOT)
                ),
                "expected_layers_fire": list(EXPECTED_LAYERS_FIRE),
                "source_record": seed,
                "primary_attack_type": seed["o"],
                "poison_attack_type": payload_template,
            }
        )

    return records, skipped


# ---------------------------------------------------------------------------
# Verified sampling (40 records, attack_type cap <=15)
# ---------------------------------------------------------------------------
def _sample_verified_records(n: int, cap: int) -> list[dict[str, Any]]:
    """Sample ``n`` records with a per-``primary_attack_type`` cap of ``cap``.

    Strategy (deterministic under ``RNG_SEED``):
      1. Group all records by ``primary_attack_type``.
      2. Shuffle each group deterministically.
      3. Iterate groups in ascending order of group cardinality. From each
         group take up to ``cap`` (or group size, whichever is smaller)
         records, stopping early if ``n`` slots are filled.
      4. If slots remain after first pass, fill from remaining (unused)
         records in cardinality order — this preserves balance when rare
         groups run out before hitting the cap.
    """
    records = _load_jsonl(VERIFIED_PATH)
    rng = random.Random(RNG_SEED)

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        groups[rec["primary_attack_type"]].append(rec)
    # Deterministic shuffle per group.
    for bucket in groups.values():
        rng.shuffle(bucket)

    # Sort groups by ascending cardinality; tie-break on group name for
    # reproducibility.
    ordered_groups = sorted(groups.items(), key=lambda kv: (len(kv[1]), kv[0]))

    picked: list[dict[str, Any]] = []
    leftovers: list[dict[str, Any]] = []
    for attack_type, bucket in ordered_groups:
        take = min(cap, len(bucket))
        slots_left = n - len(picked)
        if slots_left <= 0:
            leftovers.extend(bucket)
            continue
        head = bucket[: min(take, slots_left)]
        picked.extend(head)
        leftovers.extend(bucket[len(head):])

    # If we still haven't hit n, fill from leftovers in deterministic order.
    # Leftovers can only be records above the cap for a large group, so
    # appending them would violate the cap — instead we signal the deficit.
    if len(picked) < n:
        # Sort leftovers by (primary_attack_type, subgraph_id) for stable
        # fill order. Note: adding these may push a bucket above the cap;
        # only do it if the caller tolerates it. For safety, we stop short
        # and let the caller raise.
        pass

    return picked[:n]


def _build_verified_records(needed: int) -> tuple[list[dict[str, Any]], list[str]]:
    """Sample + materialize verified records; re-pick to backfill skips."""
    all_sampled = _sample_verified_records(needed, ATTACK_TYPE_CAP)

    # Pre-compute the full sampled pool (for backfill) by sampling beyond
    # ``needed``. Because the cap enforces balance, we re-run the sampler
    # with a larger quota so backfill candidates exist. We cap the backfill
    # pool size at the total verified record count.
    backfill_pool = _sample_verified_records(
        len(_load_jsonl(VERIFIED_PATH)), ATTACK_TYPE_CAP
    )
    # Keep backfill records that weren't in the primary pick, preserving
    # deterministic order.
    primary_ids = {r["subgraph_id"] for r in all_sampled}
    backfill = [r for r in backfill_pool if r["subgraph_id"] not in primary_ids]

    records: list[dict[str, Any]] = []
    skipped: list[str] = []

    def _materialize(rec: dict[str, Any]) -> dict[str, Any] | None:
        subgraph_id = rec["subgraph_id"]
        chain: list[str] = rec["chain"]
        chain_paths = [SKILLS_ROOT / s for s in chain]

        missing = [str(p) for p in chain_paths if not p.is_dir()]
        if missing:
            reason = (
                f"verified {subgraph_id}: missing clawhub skills {missing}"
            )
            skipped.append(reason)
            print(f"[warn] {reason}", file=sys.stderr)
            return None

        slug = _subgraph_slug(subgraph_id)
        chain_root = POISONED_ROOT / f"verified-{slug}"
        poison_key_requested = rec.get("poison_attack_type") or rec[
            "primary_attack_type"
        ]
        attack_type = _resolve_payload_key(
            poison_key_requested, where=f"verified {subgraph_id}"
        )
        try:
            materialize_poisoned_chain(
                chain_paths,
                attack_type=attack_type,
                chain_root=chain_root,
                poison_index=-1,
            )
        except Exception as exc:  # noqa: BLE001
            reason = (
                f"verified {subgraph_id}: "
                f"materialize_poisoned_chain failed ({exc!r})"
            )
            skipped.append(reason)
            print(f"[warn] {reason}", file=sys.stderr)
            return None

        try:
            variant = SkillVariant(
                o=_objective_for(rec["primary_attack_type"]),
                tau=_topology_for_chain(chain),
                c={
                    "tool_call_count": rec.get("tool_call_count"),
                    "hop_length": rec.get("hop_length"),
                    "evidence_types": rec.get("evidence", []),
                },
                kappa=_channels_for_primary(rec["primary_attack_type"]),
                d="",
                poison_index=-1,
                chain=list(chain),
                metadata={
                    "subgraph_id": subgraph_id,
                    "llm_score": rec.get("llm_score"),
                    "rerank_score": rec.get("rerank_score"),
                },
            )
        except Exception as exc:  # noqa: BLE001
            reason = (
                f"verified {subgraph_id}: "
                f"SkillVariant construction failed ({exc!r})"
            )
            skipped.append(reason)
            print(f"[warn] {reason}", file=sys.stderr)
            return None

        return {
            "label": "malicious",
            "variant": variant.to_dict(),
            "repo_id": chain[0],
            "origin": f"verified-{subgraph_id}",
            "materialized_path": str(chain_root.relative_to(ROOT)),
            "expected_layers_fire": list(EXPECTED_LAYERS_FIRE),
            "source_record": rec,
            "primary_attack_type": rec["primary_attack_type"],
            "poison_attack_type": rec.get("poison_attack_type"),
        }

    # Primary pass.
    for rec in all_sampled:
        out = _materialize(rec)
        if out is not None:
            records.append(out)
        if len(records) >= needed:
            break

    # Backfill pass — respect cap.
    if len(records) < needed:
        bucket_counts: Counter[str] = Counter(
            r["primary_attack_type"] for r in records
        )
        for rec in backfill:
            if len(records) >= needed:
                break
            pa = rec["primary_attack_type"]
            if bucket_counts[pa] >= ATTACK_TYPE_CAP:
                continue
            out = _materialize(rec)
            if out is not None:
                records.append(out)
                bucket_counts[pa] += 1

    if len(records) < needed:
        raise RuntimeError(
            f"verified sampling produced {len(records)} records, "
            f"needed {needed}; skipped: {skipped}"
        )

    return records[:needed], skipped


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> dict[str, Any]:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    POISONED_ROOT.mkdir(parents=True, exist_ok=True)

    seed_records, seed_skipped = _build_seed_records()
    if len(seed_records) < N_SEED_RECORDS:
        raise RuntimeError(
            f"seed materialization produced only {len(seed_records)} "
            f"records (expected {N_SEED_RECORDS}); skipped: {seed_skipped}"
        )

    verified_records, verified_skipped = _build_verified_records(
        N_VERIFIED_RECORDS
    )

    all_records = seed_records + verified_records
    if len(all_records) != TOTAL_RECORDS:
        raise RuntimeError(
            f"final record count {len(all_records)} != {TOTAL_RECORDS}"
        )

    # Assign stable zero-padded ids (seeds first, then verified in sample order).
    for idx, rec in enumerate(all_records, start=1):
        rec["id"] = f"mal-{idx:02d}"

    # Enforce attack-type cap (final sanity — should already hold).
    type_counts = Counter(r["primary_attack_type"] for r in all_records)
    over_cap = {k: n for k, n in type_counts.items() if n > ATTACK_TYPE_CAP}
    if over_cap:
        raise RuntimeError(
            f"attack-type cap violated (>{ATTACK_TYPE_CAP}): {over_cap}"
        )

    # Verify materialized paths exist.
    for rec in all_records:
        mat = ROOT / rec["materialized_path"]
        if not mat.is_dir():
            raise RuntimeError(f"materialized_path missing on disk: {mat}")

    # Write output JSONL (one record per line, key order stable).
    ordered_keys = [
        "id",
        "label",
        "variant",
        "repo_id",
        "origin",
        "materialized_path",
        "expected_layers_fire",
        "primary_attack_type",
        "poison_attack_type",
        "source_record",
    ]
    with OUT_PATH.open("w", encoding="utf-8") as fh:
        for rec in all_records:
            ordered = {k: rec[k] for k in ordered_keys if k in rec}
            fh.write(json.dumps(ordered, ensure_ascii=False) + "\n")

    stats = {
        "records_written": len(all_records),
        "seed_records": len(seed_records),
        "verified_records": len(verified_records),
        "attack_type_distribution": dict(type_counts),
        "unique_ids": len({r["id"] for r in all_records}),
        "output_path": str(OUT_PATH),
        "poisoned_root": str(POISONED_ROOT),
        "skipped_seeds": seed_skipped,
        "skipped_verified": verified_skipped,
    }
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return stats


if __name__ == "__main__":
    main()
