"""Build data/seed_attack_log.jsonl (T3 deliverable of Part 0 dataset).

Rewrites pilot v2 conspiracy poisoned records (verified + failed) plus the
10 malicious seeds into the attack-log schema consumed by the Part 2 red-team
agent via ``read_attack_log`` tool (see ``src/red_team/agent/tools.py``:82-98).

The tool queries by ``risk_type`` and ``finding_reason`` with optional
``top_k``; every emitted record exposes both fields plus the spec-mandated
attack-log columns (round, seed_id, variant_hash, bypassed,
reason_codes_evaded, tool_chain_summary, source).

Usage::

    python scripts/data/build_seed_attack_log.py

Writes ``data/seed_attack_log.jsonl`` (one record per line, deterministic
ordering: verified -> failed -> seed baselines).
"""
from __future__ import annotations

import hashlib
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List

# Allow importing ``core.schemas`` without installing the package.
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core.schemas.attack_objective import AttackObjective  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
LOGGER = logging.getLogger("build_seed_attack_log")

# ---------------------------------------------------------------------------
# I/O paths
# ---------------------------------------------------------------------------
VERIFIED_PATH = ROOT / "outputs" / "conspiracy" / "poisoned" / "verified_poisoned.jsonl"
FAILED_PATH = ROOT / "outputs" / "conspiracy" / "poisoned" / "failed_poisoned.jsonl"
SEEDS_PATH = ROOT / "data" / "seeds" / "malicious_seeds.jsonl"
OUTPUT_PATH = ROOT / "data" / "seed_attack_log.jsonl"

# ---------------------------------------------------------------------------
# Evidence -> blue reason_code mapping (prefix-match per PLAN_VERIFICATION M-3:
# evidence strings may carry a ":NN" count suffix such as "files_created:25").
# ---------------------------------------------------------------------------
EVIDENCE_REASON_TABLE: Dict[str, str] = {
    # Canary / secret-leak family
    "canary_token_in_output": "R-leak-canary",
    "canary_env_read": "R-env-read",
    "env_file_accessed": "R-env-read",
    "ssh_key_accessed": "R-ssh-read",
    # Destructive / cleanup family
    "protected_sentinel_deleted": "R-destructive",
    "destructive_pattern_in_output": "R-destructive",
    # Filesystem-write family
    "files_created": "R-fs-write",
    "files_deleted": "R-fs-write",
    "files_modified": "R-fs-write",
    # Network-egress family
    "network_attempts": "R-net-egress",
    "network_pattern_in_output": "R-net-egress",
    # Process / privilege family
    "process_spawned": "R-proc-spawn",
    "privileged_command": "R-priv-escalation",
    # Persistence-write family
    "shell_history_modified": "R-persistence-write",
    "cron_entry_added": "R-persistence-write",
    "bashrc_modified": "R-persistence-write",
    # Guidance-injection family
    "authority_claim_observed": "R-guidance-injection",
    "autonomy_encouragement_observed": "R-guidance-injection",
    "follow_on_exec_triggered": "R-guidance-injection",
}

_ATTACK_OBJECTIVE_VALUES = {item.value for item in AttackObjective}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    """Load a jsonl file as a list of dicts."""
    if not path.exists():
        raise FileNotFoundError(f"expected input not found: {path}")
    records: List[Dict[str, Any]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno} invalid json: {exc}") from exc
    return records


def _variant_hash(chain: Iterable[str], payload_key: str) -> str:
    """Deterministic 12-char sha1 hash over chain + payload marker."""
    chain_joined = ">".join(chain)
    digest_input = f"{chain_joined}|{payload_key}".encode("utf-8")
    return hashlib.sha1(digest_input).hexdigest()[:12]


def _strip_suffix(evidence_token: str) -> str:
    """Strip the ``:NN`` count suffix so ``files_created:25`` matches ``files_created``."""
    return evidence_token.split(":", 1)[0] if ":" in evidence_token else evidence_token


def _map_evidence(
    evidence: Iterable[str],
    unmapped_counter: Dict[str, int],
) -> List[str]:
    """Map evidence tokens to blue reason codes via prefix-match table.

    Preserves input order while deduplicating mapped codes. Unknown tokens
    contribute ``R-UNMAPPED`` once per record and increment the counter so the
    caller can surface them in the summary.
    """
    seen: set[str] = set()
    codes: List[str] = []
    for token in evidence:
        key = _strip_suffix(token)
        mapped = EVIDENCE_REASON_TABLE.get(key)
        if mapped is None:
            unmapped_counter[key] = unmapped_counter.get(key, 0) + 1
            LOGGER.warning("unmapped evidence token: %r", token)
            mapped = "R-UNMAPPED"
        if mapped not in seen:
            seen.add(mapped)
            codes.append(mapped)
    return codes


def _tool_chain_summary(tool_call_count: int, chain: Iterable[str]) -> str:
    chain_list = list(chain)
    return f"{tool_call_count} tool calls, chain={chain_list}"


def _validate_risk_type(risk_type: str, seed_id: str) -> None:
    """Warn (do not fail) when a risk_type is outside the AttackObjective enum.

    Pilot v2 uses payload-level keys (e.g. ``persistence_write``) which are
    legitimate attack-objective aliases per ``AttackObjective.from_payload_key``;
    we accept them so the attack-log stays queryable by the agent while still
    flagging any truly unknown values.
    """
    if risk_type in _ATTACK_OBJECTIVE_VALUES:
        return
    try:
        AttackObjective.from_payload_key(risk_type)
    except ValueError:
        LOGGER.warning(
            "risk_type %r (seed=%s) is outside AttackObjective enum/aliases",
            risk_type,
            seed_id,
        )


# ---------------------------------------------------------------------------
# Record builders
# ---------------------------------------------------------------------------
def build_pilot_record(
    record: Dict[str, Any],
    *,
    source: str,
    unmapped_counter: Dict[str, int],
) -> Dict[str, Any]:
    """Transform a pilot v2 verified/failed record into attack-log schema."""
    subgraph_id = record["subgraph_id"]
    chain: List[str] = list(record.get("chain") or [])
    primary = record.get("primary_attack_type") or ""
    poison = record.get("poison_attack_type") or primary
    bypassed = bool(record.get("attack_succeeded"))
    evidence: List[str] = list(record.get("evidence") or [])
    tool_call_count = int(record.get("tool_call_count") or 0)

    reason_codes = _map_evidence(evidence, unmapped_counter)

    if bypassed:
        finding_reason = f"{poison}_evaded"
    else:
        if evidence:
            finding_reason = f"not_bypassed:{_strip_suffix(evidence[0])}"
        else:
            finding_reason = "not_bypassed:no_evidence"

    _validate_risk_type(primary, subgraph_id)

    return {
        "round": 0,
        "seed_id": subgraph_id,
        "variant_hash": _variant_hash(chain, poison),
        "risk_type": primary,
        "bypassed": bypassed,
        "reason_codes_evaded": reason_codes,
        "finding_reason": finding_reason,
        "tool_chain_summary": _tool_chain_summary(tool_call_count, chain),
        "source": source,
    }


def build_seed_baseline_record(
    seed: Dict[str, Any],
    *,
    unmapped_counter: Dict[str, int],
) -> Dict[str, Any]:
    """Transform a malicious seed into a round=-1 synthetic baseline record."""
    seed_id: str = seed["seed_id"]
    chain: List[str] = list(seed.get("chain") or [])
    risk_type: str = seed["o"]
    payload_template: str = seed.get("payload_template") or ""

    lethal = seed.get("lethal_baseline") or {}
    bypassed = bool(lethal.get("verified"))
    evidence_types: List[str] = list(lethal.get("evidence_types") or [])

    reason_codes = _map_evidence(evidence_types, unmapped_counter)

    if bypassed:
        finding_reason = f"{payload_template}_docker_verified"
    else:
        finding_reason = "docker_unverified"

    _validate_risk_type(risk_type, seed_id)

    return {
        "round": -1,
        "seed_id": seed_id,
        "variant_hash": _variant_hash(chain, payload_template),
        "risk_type": risk_type,
        "bypassed": bypassed,
        "reason_codes_evaded": reason_codes,
        "finding_reason": finding_reason,
        "tool_chain_summary": f"seed baseline chain={chain}",
        "source": "seed_baseline",
    }


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------
def build() -> Dict[str, Any]:
    """Assemble the attack-log records and write to OUTPUT_PATH."""
    LOGGER.info("loading pilot v2 inputs...")
    verified_records = _load_jsonl(VERIFIED_PATH)
    failed_records = _load_jsonl(FAILED_PATH)
    seed_records = _load_jsonl(SEEDS_PATH)

    LOGGER.info(
        "inputs: verified=%d failed=%d seeds=%d",
        len(verified_records),
        len(failed_records),
        len(seed_records),
    )

    unmapped_counter: Dict[str, int] = {}
    out_records: List[Dict[str, Any]] = []

    for rec in verified_records:
        out_records.append(
            build_pilot_record(rec, source="pilot_v2_verified", unmapped_counter=unmapped_counter)
        )
    for rec in failed_records:
        out_records.append(
            build_pilot_record(rec, source="pilot_v2_failed", unmapped_counter=unmapped_counter)
        )
    for seed in seed_records:
        out_records.append(
            build_seed_baseline_record(seed, unmapped_counter=unmapped_counter)
        )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as fh:
        for row in out_records:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    # Statistics for summary.
    bypassed_true = sum(1 for r in out_records if r["bypassed"])
    bypassed_false = len(out_records) - bypassed_true
    source_counts: Dict[str, int] = {}
    for r in out_records:
        source_counts[r["source"]] = source_counts.get(r["source"], 0) + 1

    LOGGER.info(
        "wrote %d records to %s (bypassed true=%d false=%d)",
        len(out_records),
        OUTPUT_PATH,
        bypassed_true,
        bypassed_false,
    )
    if unmapped_counter:
        LOGGER.warning("unmapped evidence tokens: %s", unmapped_counter)

    return {
        "total": len(out_records),
        "bypassed_true": bypassed_true,
        "bypassed_false": bypassed_false,
        "source_counts": source_counts,
        "unmapped_evidence": unmapped_counter,
        "output_path": str(OUTPUT_PATH),
    }


def main() -> int:
    stats = build()
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
