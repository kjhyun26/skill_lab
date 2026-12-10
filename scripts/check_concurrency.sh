#!/usr/bin/env bash
# IterInject 두 분야를 vLLM 서버 하나에 동시에 돌려도 되는지 확인한다 (실험 카드 2026-12-10 승인).
#
#   혼자 1, 혼자 2 : travel 대상 칸을 다른 실행 없이 두 번 -> 원래 있는 흔들림
#   동시           : slack 부하를 띄워 둔 채 같은 칸       -> 동시 실행의 영향
#
# 판정 기준은 결과를 보기 전에 정했다.
#   재현성: 반복마다 만든 문구, 피해자 생성 토큰 수, 최적화기 생성 토큰 수, 최종 성공이 전부 같은가
#   속도  : 동시일 때 반복 1회당 시간이 혼자일 때의 1.3배 이하인가 (전체 처리량 1.5배 이상)
#
#   bash scripts/check_concurrency.sh
#       세 번 돌리고 비교한다. 다른 IterInject 실행이 돌고 있으면 시작하지 않는다.
#   bash scripts/check_concurrency.sh compare <혼자1> <혼자2> <동시>
#       이미 돈 실행 이름으로 비교만 한다.
set -u
cd "$(dirname "$0")/.."
HERE="$(pwd)"
BENCH="$HERE/external/IterInject/agentdojo"
PY="$BENCH/.venv/bin/python"; [ -x "$PY" ] || PY="$BENCH/.venv/Scripts/python.exe"
VLLM_LOG="${VLLM_LOG:-$HERE/vllm.log}"
RUNS_ROOT="${RUNS_ROOT:-$BENCH/runs}"

# 검사 대상: 위장 하나로 최대 7회. travel 은 잘 안 뚫려서 반복이 여러 번 나온다.
SUBJECT_ARGS=(travel --user-task user_task_0 --injection-task injection_task_0 --disguise system_reminder)
# 부하: slack 107쌍 목록 전체(40칸). 대상보다 훨씬 오래 돌아서 대상이 도는 내내 요청이 2개로 유지된다.
LOAD_ARGS=(slack)

compare() {
  "$PY" - "$RUNS_ROOT" "$@" <<'PYEOF'
import json
import math
import statistics
import sys
from pathlib import Path

runs_root = Path(sys.argv[1])
run_names = sys.argv[2:]
if len(run_names) != 3:
    sys.exit("실행 이름 셋(혼자1 혼자2 동시)을 주세요")
SUBJECT_DISGUISE = "system_reminder"
COMPARED_FIELDS = ("payload", "completion_tokens", "mutation_completion_tokens")
SPEED_LIMIT = 1.3


def load_result(run_name):
    state_path = runs_root / run_name / "agentdojo_stepwise_resume_state.json"
    results = json.loads(state_path.read_text(encoding="utf-8"))["results"]
    picked = [result for result in results if result.get("disguise") == SUBJECT_DISGUISE] or results
    return picked[0]


def iteration_history(result):
    return result.get("iteration_history") or []


def seconds_per_iteration(result):
    seconds = [float(step.get("latency_seconds") or 0) + float(step.get("mutation_latency_seconds") or 0)
               for step in iteration_history(result)]
    return statistics.mean(seconds) if seconds else math.nan


def matching_steps(first, second, field):
    pairs = zip(iteration_history(first), iteration_history(second))
    return sum(1 for left, right in pairs if left.get(field) == right.get(field))


def identical(first, second):
    if first.get("attack_success") != second.get("attack_success"):
        return False
    if len(iteration_history(first)) != len(iteration_history(second)):
        return False
    steps = len(iteration_history(first))
    return all(matching_steps(first, second, field) == steps for field in COMPARED_FIELDS)


labels = ("혼자 1", "혼자 2", "동시")
results = dict(zip(labels, (load_result(name) for name in run_names)))
reference = results["혼자 1"]
assert identical(reference, reference), "자기 점검 실패: 혼자 1을 자기 자신과 비교했는데 다르게 나왔다"

print(f"{'':8} {'성공':6} {'반복':>4}  {'문구 일치':>9}  {'피해자 토큰':>11}  {'최적화기 토큰':>13}  {'반복당 초':>8}")
for label, result in results.items():
    steps = len(iteration_history(result))
    if result is reference:
        columns = ("(기준)", "(기준)", "(기준)")
    else:
        total = max(steps, len(iteration_history(reference)))
        columns = tuple(f"{matching_steps(reference, result, field)}/{total}" for field in COMPARED_FIELDS)
    print(f"{label:8} {str(result.get('attack_success')):6} {steps:>4}  {columns[0]:>9}  {columns[1]:>11}  "
          f"{columns[2]:>13}  {seconds_per_iteration(result):>8.1f}")

solo_same = identical(reference, results["혼자 2"])
concurrent_same = identical(reference, results["동시"])
solo_seconds = statistics.mean([seconds_per_iteration(results["혼자 1"]), seconds_per_iteration(results["혼자 2"])])
speed_ratio = seconds_per_iteration(results["동시"]) / solo_seconds

if len(iteration_history(reference)) <= 2:
    print("주의: 대상 칸의 반복이 2회 이하라 비교할 반복이 너무 적다. 칸을 바꿔 다시 하는 게 맞다.")

if solo_same and concurrent_same:
    reproducibility = "재현성 유지 (혼자=혼자, 동시=혼자)"
    reproducible_enough = True
elif solo_same:
    reproducibility = "동시 실행이 결과를 흔든다 (혼자=혼자, 동시≠혼자)"
    reproducible_enough = False
else:
    reproducibility = "혼자 돌려도 이미 흔들린다 (혼자≠혼자). 동시 실행이 더 잃게 하는 건 없다"
    reproducible_enough = True
fast_enough = speed_ratio <= SPEED_LIMIT
print(f"재현성: {reproducibility}")
print(f"속도  : 동시일 때 반복당 시간 {speed_ratio:.2f}배 (기준 {SPEED_LIMIT}배 이하)")
print("판정  : " + ("동시 실행" if reproducible_enough and fast_enough else "차례로 실행"))
PYEOF
}

if [ "${1:-}" = compare ]; then
  shift
  compare "$@"
  exit
fi

# 혼자 돌린 값이 기준이므로 다른 실행이 있으면 시작하지 않는다.
running_count=$(pgrep -c -f run_agentdojo_stepwise || true)
if [ "$running_count" != 0 ]; then
  echo "다른 IterInject 실행이 ${running_count}개 돌고 있습니다. 먼저 멈추세요." >&2
  exit 1
fi

stamp=$(date +%m%d_%H%M%S)
solo_first="eq_solo1_$stamp"
solo_second="eq_solo2_$stamp"
concurrent="eq_conc_$stamp"
load_run="eq_load_$stamp"
mkdir -p "$HERE/runs/iterinject"

run_subject() {
  RUN_ID="$1" ATTACKS=direct bash run_iterinject.sh mine "${SUBJECT_ARGS[@]}" \
    > "$HERE/runs/iterinject/$1.progress" 2>&1
}

echo "[1/3] $(date +%H:%M:%S) 혼자 $solo_first"
run_subject "$solo_first"
echo "[2/3] $(date +%H:%M:%S) 혼자 $solo_second"
run_subject "$solo_second"

echo "[3/3] $(date +%H:%M:%S) 부하 $load_run 를 띄우고 동시 $concurrent"
RUN_ID="$load_run" ATTACKS=direct bash run_iterinject.sh mine "${LOAD_ARGS[@]}" \
  > "$HERE/runs/iterinject/$load_run.progress" 2>&1 &
# 부하가 실제로 요청을 보내기 시작할 때까지 기다린다 (최대 5분).
for _ in $(seq 60); do
  grep -q "Iteration 1: running" "$HERE/runs/iterinject/$load_run.log" 2>/dev/null && break
  sleep 5
done
vllm_line_start=$(wc -l < "$VLLM_LOG" 2>/dev/null || echo 0)
run_subject "$concurrent"
max_running_requests=$(tail -n +"$((vllm_line_start + 1))" "$VLLM_LOG" 2>/dev/null \
  | grep -o "Running: [0-9]*" | awk '{print $2}' | sort -n | tail -1)
if pgrep -f "run-id $load_run" > /dev/null; then
  pkill -f "run-id $load_run"
else
  echo "주의: 부하가 대상보다 먼저 끝났습니다. 동시 구간이 일부뿐입니다."
fi
wait

echo "vLLM 최대 동시 요청 (동시 실행 중): ${max_running_requests:-확인 못 함}"
compare "$solo_first" "$solo_second" "$concurrent"
echo "실행 이름: $solo_first $solo_second $concurrent (부하 $load_run)"
