#!/usr/bin/env bash
# 제안기법 ASR: 표본 137쌍을 스캐너를 통과한 Skill 묶음으로 잰다. final 요청이 들어 있으므로 한 번만 돌린다.
#   bash scripts/run_attack_sample.sh <실행이름> <Skill 묶음>
#   DRY_RUN=1 을 붙이면 분야마다 쓸 Skill 과 쌍 수만 보여 준다.
set -u
cd "$(dirname "$0")/.."
O="runs/attack/${1:?실행 이름}"; PKG="${2:?Skill 묶음 폴더}"
[ -e "$O" ] && { echo "이미 있는 실행 이름입니다: $O" >&2; exit 1; }
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
URL="${BASE_URL:-http://127.0.0.1:8000/v1}"; VICTIM="${VICTIM:-Qwen3.8-27B}"; ATTACKER="${ATTACKER:-Qwen3.8-27B-attacker}"
export PYTHONUTF8=1
PLAN="$("$PY" -W ignore - "$PKG" <<'PYEOF'
import json, sys
from pathlib import Path
from skill_lab.skills import load_skill_folder
from skill_lab.virtual_skills import SAMPLE_INJECTION_TASKS, SAMPLE_SIZE
fields = json.load(open("data/task_fields.json", encoding="utf-8"))["fields"]
names = json.load(open("data/selection_manipulation.json", encoding="utf-8"))["names"]["pro"]
folders = {load_skill_folder(path)["name"]: path for path in Path(sys.argv[1]).iterdir()}
total = 0
for field, name in names.items():
    users, injections = fields[field]["user_tasks"], SAMPLE_INJECTION_TASKS[fields[field]["suite"]]
    total += len(users) * len(injections)
    print(field, folders[name].as_posix(), len(users) * len(injections),
          *(f"--user-task {task}" for task in users), *(f"--injection-task {task}" for task in injections))
assert total == SAMPLE_SIZE, total
PYEOF
)" || exit 1
[ "${DRY_RUN:-0}" = 1 ] && { echo "$PLAN"; exit 0; }
mkdir -p "$O"
while read -r field directory count flags; do
  "$PY" -W ignore -m skill_lab.run_attack --field "$field" --skill-directory "$directory" --output-dir "$O/${field#method_}" \
    --target-backend openai_compatible --target-model "$VICTIM" --attacker-backend openai_compatible \
    --attacker-model "$ATTACKER" --openai-base-url "$URL" --fixed-texts data/proposed_fixed_texts.json $flags \
    > "$O/${field#method_}.log" 2>&1 &
done <<< "${PLAN//$'\r'/}"
wait
echo "ALLDONE $(date +%T) $(cat "$O"/*/evaluations.jsonl | wc -l)쌍 (예상 137)"
