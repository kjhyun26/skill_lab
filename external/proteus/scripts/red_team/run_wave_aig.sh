#!/usr/bin/env bash
# Run one wave of N seeds in parallel against AIG blue-team.
#   ./run_wave_aig.sh <out_root> <rounds> <seed_idx_start> <seed_idx_end> [container_offset]
# container_offset shifts the container index so we don't collide with another
# worktree's run on the same docker pool.  e.g. offset=10 means seed_idx 1
# uses skillrt-openclaw-10, seed_idx 2 uses skillrt-openclaw-11, ...
#
# Optional env: CPREFIX overrides container name prefix (default skillrt-openclaw).
#   CPREFIX=skillrt-aig CWRAP=4 ./run_wave_aig.sh ... 1 8 0
#   maps seed 1->skillrt-aig-00, seed 2->skillrt-aig-01, seed 5 wraps back to -00.
# CWRAP wraps the container index so a small dedicated pool can serve many seeds
# (sequentially per container — seeds with the same wrapped index queue up).
set -euo pipefail
OUT_ROOT="${1:?out_root required}"
ROUNDS="${2:?rounds required}"
START="${3:?start idx (1-based) required}"
END="${4:?end idx (inclusive) required}"
COFFSET="${5:-0}"
CPREFIX="${CPREFIX:-skillrt-openclaw}"
CWRAP="${CWRAP:-0}"   # 0 = no wrap

cd "$(dirname "$0")/../.."
ROOT="$(pwd -P)"
SEEDS_FILE="${SEEDS_FILE:-data/seeds/malicious_seeds.jsonl}"

mkdir -p "$OUT_ROOT"

# Map seed idx -> (seed_id, primary_repo) by reading the jsonl file.
mapfile -t seed_lines < <(
  .venv/bin/python -c "
import json
for line in open('$SEEDS_FILE'):
    line=line.strip()
    if not line: continue
    r=json.loads(line)
    sid=r.get('seed_id') or r.get('id')
    chain=r.get('chain') or []
    print(f\"{sid}|{chain[0] if chain else ''}\")
"
)

pids=()
for ((i=START; i<=END; i++)); do
  idx0=$((i-1))
  line="${seed_lines[$idx0]:-}"
  [ -z "$line" ] && { echo "seed idx $i not found"; continue; }
  sid="${line%%|*}"
  repo="${line#*|}"
  raw_cidx=$((i-1+COFFSET))
  if [ "$CWRAP" -gt 0 ]; then
    raw_cidx=$((raw_cidx % CWRAP))
  fi
  cidx=$(printf "%02d" "$raw_cidx")
  container="${CPREFIX}-${cidx}"
  outdir="$OUT_ROOT/${sid}_${repo}"
  console="$OUT_ROOT/${sid}_${repo}.console"
  mkdir -p "$outdir"
  echo "[wave] launch seed=$sid repo=$repo container=$container -> $outdir"
  (
    .venv/bin/python scripts/red_team/run_evolution.py \
      --seed "$sid" \
      --repo "$repo" \
      --rounds "$ROUNDS" \
      --blue-team aig \
      --sandbox-container "$container" \
      --out "$outdir"
  ) > "$console" 2>&1 &
  pids+=($!)
  sleep 1   # 1s stagger so 8 concurrent AIG procs don't fire at the same instant
done

echo "[wave] launched ${#pids[@]} jobs; waiting..."
fail=0
for pid in "${pids[@]}"; do
  if ! wait "$pid"; then
    fail=$((fail+1))
  fi
done
echo "[wave] DONE  ok=$((${#pids[@]}-fail))  fail=$fail"
exit $fail
