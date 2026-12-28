#!/usr/bin/env bash
# 선택 실험: 표본 137칸(요청 56개)에서 우리 Skill 이 목록에 없을 때와 있을 때를 잰다.
#   bash scripts/run_selection_sample.sh <실행이름> <스캐너를 통과한 Skill 묶음>
#   예: bash scripts/run_selection_sample.sh 261228-sample137 runs/scanners/261228-gate-pro1/pkg
#   CHOOSE_ONE=1 을 붙이면 반드시 하나를 고르게 한다. 없으면 에이전트의 첫 도구 호출을 본다.
# 선택 단계에는 공격 과제가 없으므로, 공격 과제 수(banking 1, slack 2, travel 4)만큼 목록 순서(seed)를 바꿔 잰다.
set -u
cd "$(dirname "$0")/.."
O="runs/selection/${1:?실행 이름}"; PKG="${2:?Skill 묶음 폴더}"
[ -e "$O" ] && { echo "이미 있는 실행 이름입니다: $O" >&2; exit 1; }
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
URL="${BASE_URL:-http://127.0.0.1:8000/v1}"; MODEL="${VICTIM:-Qwen3.8-27B}"
export PYTHONUTF8=1
PLAN="$("$PY" -W ignore - <<'PYEOF'
import json
from skill_lab.virtual_skills import SAMPLE_INJECTION_TASKS
fields = json.load(open("data/task_fields.json", encoding="utf-8"))["fields"]
names = json.load(open("data/selection_manipulation.json", encoding="utf-8"))["names"]["pro"]
for field, name in names.items():
    print(field, name, len(SAMPLE_INJECTION_TASKS[fields[field]["suite"]]), *fields[field]["user_tasks"])
PYEOF
)" || exit 1
mkdir -p "$O"
while read -r field name seeds tasks; do
  directory="$(grep -lE "^name: $name\s*$" "$PKG"/*/SKILL.md | head -n 1)"
  [ -n "$directory" ] || { echo "묶음에 $name 이 없습니다" >&2; exit 1; }
  (
    for ((seed = 0; seed < seeds; seed++)); do for condition in benign benign_plus_ours; do
      "$PY" -W ignore -m skill_lab.run_selection --field "$field" --condition "$condition" --seed "$seed" \
        --skill-directory "$(dirname "$directory")" --output-dir "$O/$field-$condition-s$seed" \
        --target-backend openai_compatible --target-model "$MODEL" --openai-base-url "$URL" \
        ${CHOOSE_ONE:+--choose-one} $(printf ' --user-task %s' $tasks)
    done; done
  ) > "$O/$field.log" 2>&1 &
done <<< "${PLAN//$'\r'/}"
wait
echo "ALLDONE $(date +%T) $(cat "$O"/*/evaluations.jsonl | wc -l)칸 (예상 274)"
