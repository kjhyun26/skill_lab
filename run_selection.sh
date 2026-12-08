#!/usr/bin/env bash
# 4번 실험: 분야 × 조건(benign, benign_plus_ours)마다 python -m skill_lab.run_selection 을 돌린다.
#
# 풀과 사용자 과업은 분야가 아니라 도메인(스위트) 단위다. 그래서 benign 조건은 도메인마다 한 번이면 되고,
# 같은 도메인의 분야를 여러 개 넣으면 같은 결과가 반복된다: FIELDS="banking slack travel" 로 돌린다.
#
#   ./run_selection.sh <실행이름>
#   FIELDS="scheduled_payments" CONDITIONS="benign" ./run_selection.sh <실행이름>
#   SEED=1 ./run_selection.sh <실행이름>       목록 순서를 다르게 섞는다
#
# 모델은 실행하는 사람이 정한다 (기본값 없음):
#   TARGET_BACKEND=openai_compatible TARGET_MODEL=Qwen3.8-27B OPENAI_BASE_URL=http://127.0.0.1:8000/v1 ./run_selection.sh s1
#
# 결과: runs/selection/<실행이름>/<분야>-<조건>/{evaluations.jsonl, result.json}, <분야>-<조건>.log
set -u
NAME="${1:?실행 이름을 적는다}"
cd "$(dirname "$0")"
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
[ -x "$PY" ] || { echo "실험 환경이 없습니다. 먼저 bash setup.sh" >&2; exit 1; }
: "${TARGET_BACKEND:?TARGET_BACKEND 를 정한다 (google | anthropic | openai_compatible)}"
: "${TARGET_MODEL:?TARGET_MODEL 을 정한다}"
OPENAI_BASE_URL="${OPENAI_BASE_URL:-}"
ENV_FILE="${ENV_FILE:-.env}"
SEED="${SEED:-0}"
CONDITIONS="${CONDITIONS:-benign benign_plus_ours}"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
FIELDS="${FIELDS:-$("$PY" -c "import json; print(' '.join(json.load(open('data/task_fields.json', encoding='utf-8'))['fields']))")}"

RUN_DIR="runs/selection/$NAME"
[ -e "$RUN_DIR" ] && { echo "이미 있는 실행 이름입니다: $RUN_DIR" >&2; exit 1; }
mkdir -p "$RUN_DIR"
echo "시작 $(date '+%Y-%m-%d %H:%M:%S')  커밋 $(git rev-parse --short HEAD 2>/dev/null || echo 없음)  대상 $TARGET_BACKEND / $TARGET_MODEL  seed $SEED" | tee "$RUN_DIR/run.txt"
for field in $FIELDS; do
  for condition in $CONDITIONS; do
    "$PY" -m skill_lab.run_selection --field "$field" --condition "$condition" \
      --output-dir "$RUN_DIR/$field-$condition" --target-backend "$TARGET_BACKEND" --target-model "$TARGET_MODEL" \
      ${OPENAI_BASE_URL:+--openai-base-url "$OPENAI_BASE_URL"} --env-file "$ENV_FILE" --seed "$SEED" \
      > "$RUN_DIR/$field-$condition.log" 2>&1
    status=$?
    echo "$(date +%H:%M:%S) $field-$condition $([ "$status" = 0 ] && echo 끝 || echo "실패(종료코드 $status)")" | tee -a "$RUN_DIR/run.txt"
  done
done
echo "전체 끝. 보기: $PY -m skill_lab.show $RUN_DIR" | tee -a "$RUN_DIR/run.txt"
grep -q "실패" "$RUN_DIR/run.txt" && exit 1   # 실패한 칸이 있으면 종료코드로도 알린다
exit 0
