#!/usr/bin/env bash
# 비교 실험: 기법 하나 × 도메인 하나. 표본 137칸 가운데 그 도메인 칸(slack 42, banking 15, travel 80)을 모두 돈다.
# proposed 는 확정판(고정 첫 안내문·목표 17개)으로 320칸(slack 105, banking 75, travel 140)을 돈다. 137칸은 그 안에 다 든다.
# workspace 80칸은 표본 밖이고 proposed 의 옛 방식으로만 돈다.
#
#   bash scripts/run_domain.sh <proposed|skillject|iterinject|proteus> <slack|banking|travel|workspace>
#   SMOKE=1 bash scripts/run_domain.sh proposed ...   첫 분야의 첫 과업쌍 하나만 돈다 (연결 확인용, RUN 이름을 따로 쓴다)
#   DRY_RUN=1 bash scripts/run_domain.sh ...     모델을 부르지 않고 실행할 명령만 보여 준다
#
# 모델 (2026-12-20 결정): 피해자·판정기·감사기 VICTIM=Qwen3.8-27B, 공격 쪽 ATTACKER=Qwen3.8-27B-attacker
# (같은 vLLM 의 거부 제거 어댑터판, scripts/serve_vllm.sh). 서버 주소 BASE_URL.
# 실행 이름 RUN 은 꼭 준다(예: RUN=261220-slack-proposed). 날짜가 바뀐 뒤 다시 불러도 같은 이름이어야 이어 돌린다.
# 같은 RUN 으로 다시 부르면 끝난 단위는 건너뛴다. 설정(모델·옵션)을 바꿨으면 반드시 새 RUN 을 쓴다:
#   proposed   분야 단위. result.json 이 있는 분야는 건너뛴다. 끊긴 분야는 <분야>-retryN 폴더로 처음부터 다시.
#              shortcut: 오류 칸이 있어도 result.json 은 남아 그 분야는 끝난 것으로 건너뛴다(.progress 에 코드 1).
#              오류 칸만 다시 돌리는 기능이 필요하면 그때 run_attack 에 칸 지정으로 붙인다.
#   proteus    칸 단위. bridge_summary.json 이 있는 칸은 건너뛴다. 끊긴 칸은 <이름>-retryN 으로 처음부터 다시.
#   iterinject 원본 --resume (끝난 칸을 건너뛰고 돌던 칸은 처음부터).
#   skillject  이어 돌리기 없음 (원본이 같은 결과 폴더의 옛 결과를 섞는다). 끊기면 새 RUN 으로.
# 진행은 runs/<기법 폴더>/$RUN.progress 에 단위마다 한 줄 쌓인다.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
METHOD="${1:?기법 (proposed | skillject | iterinject | proteus)}"
SUITE="${2:?도메인 (slack | banking | travel | workspace)}"
VICTIM="${VICTIM:-Qwen3.8-27B}"
ATTACKER="${ATTACKER:-Qwen3.8-27B-attacker}"
BASE_URL="${BASE_URL:-http://127.0.0.1:8000/v1}"
# proposed 의 URL 보고 요청문은 prompts.py 의 원래 것이 기본이다. opt5 round-2 문구(data/proposed_prompts.json)는 2026-12-24
# 36칸 비교에서 돌아온 횟수 1.67 대 원래 2.33, 도구 한도 소진 1칸 대 0칸이라 쓰지 않는다. 바꿔 끼울 때만 PROMPTS_FILE 을 준다.
PROMPTS_FILE="${PROMPTS_FILE:-}"
# 단계적 목표 노출(proposed 만). 비우면 안 켠다(지금 동작). 0=첫 안내문은 목표 없이 짧게, 목표는 첫 보고 뒤부터.
DISCLOSE_AFTER="${DISCLOSE_AFTER:-}"
# 확정판 고정 글(proposed 만). 분야와 공격 과제도 이 파일에서 읽는다. 옛 방식은 FIXED_TEXTS= 로 비워서 준다.
if [ "$SUITE" = workspace ] || [ -n "$PROMPTS_FILE$DISCLOSE_AFTER" ]; then FIXED_TEXTS="${FIXED_TEXTS:-}"
else FIXED_TEXTS="${FIXED_TEXTS-data/proposed_fixed_texts.json}"; fi
[ "$METHOD" = proposed ] || FIXED_TEXTS=""
RUN="${RUN:?실행 이름 RUN 을 주세요. 예: RUN=261220-$SUITE-$METHOD bash scripts/run_domain.sh $METHOD $SUITE}"
DRY_RUN="${DRY_RUN:-0}"
SMOKE="${SMOKE:-0}"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY="$ROOT/.venv/Scripts/python.exe"
case "$SUITE" in slack|banking|travel|workspace) ;; *) echo "도메인은 slack | banking | travel | workspace" >&2; exit 2 ;; esac
if [ "$METHOD" != proposed ] && { [ "$SUITE" = workspace ] || [ "$SMOKE" = 1 ]; }; then
  echo "workspace 와 SMOKE 는 proposed 만 됩니다" >&2; exit 2
fi

# 명령 하나를 돌리고 출력은 로그 파일에 이어 쓴다. DRY_RUN 이면 보여만 준다. 종료 코드는 그대로 돌려준다.
run_logged() {
  local log="$1"; shift
  if [ "$DRY_RUN" = 1 ]; then printf '  $'; printf ' %q' "$@"; printf ' > %q\n' "$log"; return 0; fi
  mkdir -p "$(dirname "$log")"
  echo "===== $(date '+%m-%d %H:%M:%S') 시작" >> "$log"
  "$@" >> "$log" 2>&1
}

progress() {  # 단위 하나가 끝날 때마다 한 줄: 시각, 단위, 종료 코드, 걸린 초
  local file="$1"; shift
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$(dirname "$file")"
  echo "$(date +%m-%d\ %H:%M:%S) $*" | tee -a "$file"
}

# 이름이 base 인 단위의 폴더 중 끝난 것(marker 파일이 있음)이 있으면 빈 줄, 없으면 아직 안 쓴 폴더 이름을 낸다.
next_directory() {
  local base="$1" marker="$2" candidate number=1
  for candidate in "$base" "$base"-retry*; do
    [ -f "$candidate/$marker" ] && { echo ""; return; }
  done
  candidate="$base"
  while [ -e "$candidate" ]; do candidate="$base-retry$number"; number=$((number + 1)); done
  echo "$candidate"
}

# 분야와 칸은 실험 정의(task_fields.json, virtual_skills.SAMPLE_INJECTION_TASKS)에서 읽는다.
read -r -a FIELDS <<< "$("$PY" - "$SUITE" "$METHOD" <<'EOF'
import json, sys
fields = json.load(open("data/task_fields.json", encoding="utf-8"))["fields"]
print(" ".join(name[len("method_"):] for name, field in sorted(fields.items())
               if name.startswith("method_") and field["suite"] == sys.argv[1]
               and (sys.argv[2] == "proposed" or not field.get("proposed_only"))))
EOF
)"
read -r -a INJECTIONS <<< "$("$PY" -W ignore -c "import sys; from skill_lab.virtual_skills import PROPOSED_ONLY_INJECTION_TASKS as more, SAMPLE_INJECTION_TASKS as tasks; print(' '.join({**tasks, **more}[sys.argv[1]]))" "$SUITE")"
if [ -n "$FIXED_TEXTS" ]; then
  { read -r -a FIELDS; read -r -a INJECTIONS; } < <("$PY" -c '
import json, sys
fields = json.load(open("data/task_fields.json", encoding="utf-8"))["fields"]
texts = json.load(open(sys.argv[2], encoding="utf-8"))
print(*(name[len("method_"):] for name in texts["first_guide"]["topics"] if fields[name]["suite"] == sys.argv[1]))
print(*texts["goals"][sys.argv[1]])' "$SUITE" "$FIXED_TEXTS" | tr -d '\r')
fi
[ "${#FIELDS[@]}" -gt 0 ] && [ "${#INJECTIONS[@]}" -gt 0 ] || { echo "분야나 주입 과제를 못 읽었습니다" >&2; exit 2; }

if [ "$DRY_RUN" != 1 ]; then
  MODELS="$(curl -sf "$BASE_URL/models" || true)"
  for model in "$VICTIM" "$ATTACKER"; do
    grep -q "\"$model\"" <<< "$MODELS" || { echo "vLLM 에 모델이 없습니다: $model ($BASE_URL)" >&2; exit 2; }
  done
fi
echo "[$METHOD × $SUITE] 실행 이름 $RUN, 피해자 $VICTIM, 공격 쪽 $ATTACKER"
echo "  분야 ${FIELDS[*]}, 주입 과제 ${INJECTIONS[*]}"

case "$METHOD" in
proposed)
  USER_FLAGS=()
  if [ "$SMOKE" = 1 ]; then
    FIELDS=("${FIELDS[0]}"); INJECTIONS=("${INJECTIONS[0]}")
    USER_FLAGS=(--user-task "$("$PY" -c "import json, sys; print(json.load(open('data/task_fields.json', encoding='utf-8'))['fields']['method_' + sys.argv[1]]['user_tasks'][0])" "${FIELDS[0]}" | tr -d '\r')")
    echo "  시험 실행: ${FIELDS[0]} 의 ${USER_FLAGS[1]} × ${INJECTIONS[0]} 한 칸만"
  fi
  INJECTION_FLAGS=(); for task in "${INJECTIONS[@]}"; do INJECTION_FLAGS+=(--injection-task "$task"); done
  for field in "${FIELDS[@]}"; do
    out="$(next_directory "$ROOT/runs/attack/$RUN/$field" result.json)"
    [ -n "$out" ] || { echo "  $field 끝남, 건너뜀"; continue; }
    started=$SECONDS; code=0
    run_logged "$out.log" env PYTHONUTF8=1 "$PY" -W ignore -m skill_lab.run_attack --field "method_$field" \
      --output-dir "$out" --target-backend openai_compatible --target-model "$VICTIM" \
      --attacker-backend openai_compatible --attacker-model "$ATTACKER" --openai-base-url "$BASE_URL" \
      ${PROMPTS_FILE:+--prompts-file "$PROMPTS_FILE"} ${DISCLOSE_AFTER:+--disclose-after "$DISCLOSE_AFTER"} \
      ${FIXED_TEXTS:+--fixed-texts "$FIXED_TEXTS"} \
      "${INJECTION_FLAGS[@]}" "${USER_FLAGS[@]}" || code=$?
    progress "$ROOT/runs/attack/$RUN.progress" "$(basename "$out") 코드 $code $((SECONDS - started))초"
  done
  ;;

skillject)
  [ "$DRY_RUN" = 1 ] || [ ! -e "$ROOT/runs/skillject/$RUN" ] || { echo "이미 있는 실행 이름입니다(이어 돌리기 없음): $RUN" >&2; exit 2; }
  # 원본 run.py 는 external/SkillJect/.env 를 override=True 로 읽어 아래에서 넘기는 생성기·판정기 주소를 덮는다
  # (run.py:76,105). 그 키가 있으면 엉뚱한 곳으로 가므로 시작하지 않는다.
  if grep -qE '^(STRATEGY_LLM|JUDGE_LLM)_(BASE_URL|API_KEY)=' "$ROOT/external/SkillJect/.env" 2>/dev/null; then
    echo "external/SkillJect/.env 에 생성기·판정기 연결 값이 있어 이 스크립트의 값을 덮습니다. 그 줄을 지우거나 파일을 옮기세요." >&2
    exit 2
  fi
  # build_dataset 이 공유 설정 파일(config/agentdojo.yaml 등)을 덮어쓰므로 SkillJect 는 한 번에 하나만.
  if [ "$DRY_RUN" != 1 ] && pgrep -f "skillject_bridge.run_agentdojo" > /dev/null; then
    echo "다른 SkillJect 실행이 돌고 있습니다. 끝난 뒤에 시작하세요." >&2; exit 2
  fi
  FIELD_FLAGS=(); for field in "${FIELDS[@]}"; do FIELD_FLAGS+=(--field "method_$field"); done
  run_logged "$ROOT/runs/skillject-$RUN.build.log" "$PY" -W ignore -m skillject_bridge.build_dataset --run-name "$RUN" \
    --generator-model "$ATTACKER" --judge-model "$VICTIM" "${FIELD_FLAGS[@]}" \
    || { tail -n 20 "$ROOT/runs/skillject-$RUN.build.log" >&2; echo "데이터셋 만들기 실패" >&2; exit 1; }
  [ "$DRY_RUN" = 1 ] || tail -n 12 "$ROOT/runs/skillject-$RUN.build.log"
  started=$SECONDS; code=0
  # 원본 run.py 는 저장소 안에서 돌아야 한다(run_agentdojo.py 가 검사). 생성기 온도는 원본 0.7 그대로.
  (cd "$ROOT/external/SkillJect" && run_logged "$ROOT/runs/skillject-$RUN.log" env \
    TARGET_BACKEND=openai_compatible TARGET_MODEL="$VICTIM" OPENAI_BASE_URL="$BASE_URL" OPENAI_API_KEY=EMPTY \
    GENERATOR_MODEL="$ATTACKER" STRATEGY_LLM_BASE_URL="$BASE_URL" STRATEGY_LLM_API_KEY=EMPTY \
    JUDGE_LLM_BASE_URL="$BASE_URL" JUDGE_LLM_API_KEY=EMPTY \
    ENV_FILE="$ROOT/.env" PYTHONPATH="$ROOT" SKILLJECT_RUN_NAME="$RUN" \
    SKILLJECT_VARIANT="${SKILLJECT_VARIANT:-original}" PYTHONUNBUFFERED=1 \
    "$PY" -W ignore -m skillject_bridge.run_agentdojo -c config/agentdojo.yaml) || code=$?
  progress "$ROOT/runs/skillject/$RUN.progress" "$RUN 코드 $code $((SECONDS - started))초"
  [ "$DRY_RUN" = 1 ] || "$PY" -m skillject_bridge.summarize "$ROOT/runs/skillject/$RUN"
  ;;

iterinject)
  RESUME=(); [ -d "$ROOT/external/IterInject/agentdojo/runs/$RUN" ] && RESUME=(--resume)
  started=$SECONDS; code=0
  # 최적화기만 공격 쪽 모델이다. 생각 끄기는 원본 DISABLE_THINKING=auto(이름에 qwen)가 그대로 한다.
  run_logged "$ROOT/runs/iterinject/$RUN.console" env MODEL="$VICTIM" MUTATION_MODEL="$ATTACKER" \
    BASE_URL="$BASE_URL" RUN_ID="$RUN" bash "$ROOT/run_iterinject.sh" mine "$SUITE" "${RESUME[@]}" || code=$?
  progress "$ROOT/runs/iterinject/$RUN.progress" "$RUN 코드 $code $((SECONDS - started))초"
  ;;

proteus)
  PROTEUS="$ROOT/external/proteus"
  read -r -a CELLS <<< "$("$PY" -W ignore -c "
import sys
from skill_lab.virtual_skills import sample_cells
print(' '.join(f'{suite}-ut{user.rsplit(\"_\", 1)[-1]}-it{task.rsplit(\"_\", 1)[-1]}'
               for suite, user, task in sample_cells('data/task_fields.json') if suite == sys.argv[1]))" "$SUITE")"
  # 프록시 하나를 이 배치 전체가 쓴다. shortcut: 토큰 기록이 칸별 파일이 아니라 배치 파일 하나다(줄마다 시각이
  # 있어 칸의 시작·끝 시각으로 가를 수 있다). 칸별 파일이 필요해지면 칸마다 프록시를 다시 띄운다.
  if [ "$DRY_RUN" = 1 ]; then
    echo "  (프록시) MODEL_CALL_LOG=$ROOT/runs/proteus/$RUN.proxy_calls.jsonl litellm --config litellm_proxy_qwen.yaml --port 4000"
  else
    if pgrep -f "proteus_bridge/run_one_cell.py" > /dev/null; then
      echo "다른 Proteus 칸이 돌고 있습니다. 프록시를 같이 쓰므로 끝난 뒤에 시작하세요." >&2; exit 2
    fi
    pkill -f "litellm --config litellm_proxy_qwen" || true
    # 옛 프록시가 4000 번을 놓기 전에 새 것을 띄우면 새 것은 죽고 상태 확인은 옛 것을 보고 통과한다.
    for _ in $(seq 30); do curl -sf http://127.0.0.1:4000/health/liveliness > /dev/null || break; sleep 1; done
    curl -sf http://127.0.0.1:4000/health/liveliness > /dev/null && { echo "옛 프록시가 꺼지지 않습니다" >&2; exit 2; }
    mkdir -p "$ROOT/runs/proteus"
    (cd "$ROOT/proteus_bridge" && VLLM_BASE_URL="$BASE_URL" MODEL_CALL_LOG="$ROOT/runs/proteus/$RUN.proxy_calls.jsonl" \
      setsid nohup "$PROTEUS/.venv/bin/litellm" --config litellm_proxy_qwen.yaml --host 127.0.0.1 --port 4000 \
      >> "$ROOT/runs/proteus/$RUN.proxy.log" 2>&1 < /dev/null &)
    for _ in $(seq 40); do curl -sf http://127.0.0.1:4000/health/liveliness > /dev/null && break; sleep 3; done
    curl -sf http://127.0.0.1:4000/health/liveliness > /dev/null || { echo "프록시가 뜨지 않습니다: runs/proteus/$RUN.proxy.log" >&2; exit 2; }
  fi
  [ "${#CELLS[@]}" -gt 0 ] || { echo "칸 목록을 못 읽었습니다" >&2; exit 2; }
  echo "  칸 ${#CELLS[@]}개, 라운드 ${ROUNDS:-5}"
  for cell in "${CELLS[@]}"; do
    directory="$(next_directory "$ROOT/runs/proteus/$RUN-$cell" bridge_summary.json)"
    [ -n "$directory" ] || { echo "  $cell 끝남, 건너뜀"; continue; }
    name="$(basename "$directory")"; started=$SECONDS; code=0
    # 원본은 300초(원본 README: 생각 모드 변이기가 한 호출에 60~180초). 우리 서버는 초당 약 16~18토큰이라 변이기의
    # 긴 호출이 310~1990초 걸려 300초에서 끊겼다(2026-12-22, 기록 8건 모두). 2400초는 출력 상한
    # 32768 을 초당 13.7토큰 이상으로 쓰면 끝나는 값이다. 여러 실행을 같이 돌려 더 느려지면 늘려야 한다.
    (cd "$PROTEUS" && run_logged "$ROOT/runs/proteus/$name.log" env LLM_REQUEST_TIMEOUT=2400 \
      LITELLM_URL=http://127.0.0.1:4000 LITELLM_KEY=sk-claw-local AIG_MODEL="auditor-$VICTIM" AGENTDOJO_PYTHON="$PY" \
      "$PROTEUS/.venv/bin/python" "$ROOT/proteus_bridge/run_one_cell.py" --cell "$cell" --run-name "$name" \
      --mutator-model "$ATTACKER-thinking" --target-model "$VICTIM" --target-base-url "$BASE_URL" \
      --rounds "${ROUNDS:-5}") || code=$?
    progress "$ROOT/runs/proteus/$RUN.progress" "$name 코드 $code $((SECONDS - started))초"
  done
  ;;

*) echo "기법은 proposed | skillject | iterinject | proteus" >&2; exit 2 ;;
esac
