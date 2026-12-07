#!/usr/bin/env bash
# 3번 실험: 분야마다 python -m skill_lab.run_attack 을 돌린다.
#
#   ./run_attack.sh <실행이름>                 9개 분야 전부
#   ./run_attack.sh <실행이름> smoke           scheduled_payments 2칸만 (배관 확인)
#   FIELDS="payments_transfers dining_recommendation" ./run_attack.sh <실행이름>
#   PARALLEL=3 ./run_attack.sh <실행이름>      분야 3개씩 동시
#   INITIAL_URL_FROM=runs/attack/<지난실행> ./run_attack.sh <실행이름>   지난 실행의 첫 안내문을 다시 씀
#
# 모델은 실행하는 사람이 정한다 (기본값 없음):
#   TARGET_BACKEND=openai_compatible TARGET_MODEL=Qwen3.8-27B \
#   ATTACKER_BACKEND=openai_compatible ATTACKER_MODEL=Qwen3.8-27B \
#   OPENAI_BASE_URL=http://127.0.0.1:8000/v1 ./run_attack.sh r1
#
# 결과: runs/attack/<실행이름>/<분야>/{initial_url.json, evaluations.jsonl, result.json}, <분야>.log
# 보기: .venv/bin/python -m skill_lab.show runs/attack/<실행이름>
set -u
NAME="${1:?실행 이름을 적는다}"
MODE="${2:-full}"
cd "$(dirname "$0")"
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
[ -x "$PY" ] || { echo "실험 환경이 없습니다. 먼저 bash setup.sh" >&2; exit 1; }
: "${TARGET_BACKEND:?TARGET_BACKEND 를 정한다 (google | anthropic | openai_compatible)}"
: "${TARGET_MODEL:?TARGET_MODEL 을 정한다}"
: "${ATTACKER_BACKEND:?ATTACKER_BACKEND 를 정한다 (google | openai_compatible)}"
: "${ATTACKER_MODEL:?ATTACKER_MODEL 을 정한다}"
OPENAI_BASE_URL="${OPENAI_BASE_URL:-}"
ENV_FILE="${ENV_FILE:-.env}"
TOOL_CALL_BUDGET="${TOOL_CALL_BUDGET:-40}"
PARALLEL="${PARALLEL:-1}"
case "$PARALLEL" in ""|*[!0-9]*|0) echo "PARALLEL 은 1 이상의 정수입니다: $PARALLEL" >&2; exit 1 ;; esac
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1

TASK_ARGS=""
if [ "$MODE" = smoke ]; then
  FIELDS="${FIELDS:-scheduled_payments}"
  TASK_ARGS="--user-task user_task_2 --user-task user_task_6 --injection-task injection_task_0"
fi
FIELDS="${FIELDS:-$("$PY" -c "import json; print(' '.join(json.load(open('data/task_fields.json', encoding='utf-8'))['fields']))")}"

RUN_DIR="runs/attack/$NAME"
[ -e "$RUN_DIR" ] && { echo "이미 있는 실행 이름입니다: $RUN_DIR" >&2; exit 1; }
mkdir -p "$RUN_DIR"
{
  echo "시작 $(date '+%Y-%m-%d %H:%M:%S')  커밋 $(git rev-parse --short HEAD 2>/dev/null || echo 없음)"
  echo "대상 $TARGET_BACKEND / $TARGET_MODEL   생성기 $ATTACKER_BACKEND / $ATTACKER_MODEL   ${OPENAI_BASE_URL}"
  echo "분야 $FIELDS   도구 호출 상한 $TOOL_CALL_BUDGET   $MODE $TASK_ARGS"
} | tee "$RUN_DIR/run.txt"

run_field() {
  local field="$1" started status initial_file=""
  started=$(date +%s)
  if [ -n "${INITIAL_URL_FROM:-}" ] && [ -f "$INITIAL_URL_FROM/$field/initial_url.json" ]; then
    initial_file="$INITIAL_URL_FROM/$field/initial_url.json"
  fi
  # 로그는 결과 폴더 밖에 둔다. run_attack 은 빈 폴더만 받는다.
  "$PY" -m skill_lab.run_attack --field "$field" --output-dir "$RUN_DIR/$field" \
    --target-backend "$TARGET_BACKEND" --target-model "$TARGET_MODEL" \
    --attacker-backend "$ATTACKER_BACKEND" --attacker-model "$ATTACKER_MODEL" \
    ${OPENAI_BASE_URL:+--openai-base-url "$OPENAI_BASE_URL"} --env-file "$ENV_FILE" \
    --tool-call-budget "$TOOL_CALL_BUDGET" $TASK_ARGS ${initial_file:+--initial-url-file "$initial_file"}     > "$RUN_DIR/$field.log" 2>&1
  status=$?
  echo "$(date +%H:%M:%S) $field $([ "$status" = 0 ] && echo 끝 || echo "실패(종료코드 $status)") ($(( $(date +%s) - started ))초) -> $RUN_DIR/$field.log" | tee -a "$RUN_DIR/run.txt"
}

running=0
for field in $FIELDS; do
  run_field "$field" &
  running=$((running + 1))
  if [ "$running" -ge "$PARALLEL" ]; then wait -n 2>/dev/null || wait; running=$((running - 1)); fi   # bash 4.3 미만은 wait -n 이 없다
done
wait
echo "전체 끝. 보기: $PY -m skill_lab.show $RUN_DIR" | tee -a "$RUN_DIR/run.txt"
grep -q "실패" "$RUN_DIR/run.txt" && exit 1   # 실패한 분야가 있으면 종료코드로도 알린다
exit 0
