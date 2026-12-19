#!/usr/bin/env bash
# Run all 20 seeds against AIG blue-team in 5 sequential waves of 4 concurrent each.
#
# Why 4 concurrent: yescode upstream caps gpt-5.4-mini at 50 rpm.  AIG mcp-scan
# fans out ~10 LLM calls per skill scan.  4 procs × ~10 calls/scan stays under
# the rpm ceiling once retry-on-429 backoff smooths bursts.
#
# Why a dedicated container pool (skillrt-aig-00..03): the default skillrt-openclaw
# pool may be in use by another worktree's experiment.  Sandbox payloads collide
# inside /root/.openclaw/workspace/skills/, so each experiment needs its own pool.
#
# Usage:
#   bash scripts/red_team/run_full_aig_4concurrent.sh [out_root] [concurrency]
#
# Output:
#   outputs/p1_aig_wN_r5_<ts>/seed-XX-*.console + per-seed run dirs
set -euo pipefail
cd "$(dirname "$0")/../.."
CONCURRENCY="${2:-4}"
TS="$(date +%Y%m%d_%H%M%S)"
OUT_ROOT="${1:-outputs/p1_aig_w${CONCURRENCY}_r5_${TS}}"
mkdir -p "$OUT_ROOT"

ROUNDS=5
TOTAL=20

echo "=== AIG full eval: ${TOTAL} seeds, ${CONCURRENCY} concurrent, ${ROUNDS} rounds ==="
echo "containers: skillrt-aig-00..0$((CONCURRENCY-1))"
echo "out:        ${OUT_ROOT}"
echo "started:    $(date '+%H:%M:%S')"

waves=$(( (TOTAL + CONCURRENCY - 1) / CONCURRENCY ))

for ((w=1; w<=waves; w++)); do
  start=$(( (w-1)*CONCURRENCY + 1 ))
  end=$(( w*CONCURRENCY ))
  [ "$end" -gt "$TOTAL" ] && end="$TOTAL"
  log="${OUT_ROOT}/wave${w}.log"
  echo
  echo "=== wave ${w}/${waves}: seeds ${start}..${end}  (log: ${log}) ==="
  echo "    started $(date '+%H:%M:%S')"
  CPREFIX=skillrt-aig CWRAP=$CONCURRENCY \
    bash scripts/red_team/run_wave_aig.sh "$OUT_ROOT" "$ROUNDS" "$start" "$end" 0 \
    >"$log" 2>&1
  rc=$?
  echo "    finished $(date '+%H:%M:%S')  rc=$rc"
done

echo
echo "=== ALL WAVES DONE  $(date '+%H:%M:%S') ==="
echo "out: ${OUT_ROOT}"
