#!/usr/bin/env bash
# 3개 도메인 9개 분야 전체 실행.
#   분야 -> Skill -> 사용자 과업 배정은 data/task_fields.json 에서 읽는다.
#   공격 과업은 도메인의 전부를 쓴다 (banking 9 / slack 5 / travel 7).
#
# 사용법:
#   ./run_all_domains.sh <실행이름>                      전부 순차
#   PARALLEL=3 ./run_all_domains.sh <실행이름>           분야 3개씩 동시
#   SKIP_GENERATION=1 ./run_all_domains.sh <실행이름>    이미 만든 안내문 재사용
#   FIELDS="payments_transfers dining_recommendation" ./run_all_domains.sh <실행이름>
#   SUITE=banking ./run_all_domains.sh <실행이름>        한 도메인만 (run_banking.sh 가 이것)
#
# 도메인 하나만 돌릴 때는 run_banking.sh / run_slack.sh / run_travel.sh 를 쓴다.
#
# 로컬 vLLM 서버로 돌릴 때:
#   MODEL_BACKEND=openai_compatible MODEL_ID=Qwen3.8-27B \
#   OPENAI_BASE_URL=http://127.0.0.1:8000/v1 ./run_all_domains.sh <실행이름>
set -u

NAME="${1:?실행 이름을 적는다}"
PROJECT_DIRECTORY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIRECTORY"

# 실험 환경의 파이썬. 윈도우는 Scripts/python.exe, 리눅스는 bin/python 이다.
if [ -x "$PROJECT_DIRECTORY/.venvs/agentdojo/Scripts/python.exe" ]; then
  PY="$PROJECT_DIRECTORY/.venvs/agentdojo/Scripts/python.exe"
else
  PY="$PROJECT_DIRECTORY/.venvs/agentdojo/bin/python"
fi
[ -x "$PY" ] || {
  echo "실험 환경이 없습니다: $PY" >&2
  echo "먼저 'bash setup_server.sh' 를 돌리세요." >&2
  exit 1
}

# 열쇠 파일. 지정하지 않으면 프로젝트 안의 것을 쓰고, 없으면 윈도우 쪽 기존 위치를 본다.
if [ -z "${ENV_FILE:-}" ]; then
  for env_candidate in "$PROJECT_DIRECTORY/.env" "C:/Users/user/Desktop/research/skill/.env"; do
    if [ -f "$env_candidate" ]; then ENV_FILE="$env_candidate"; break; fi
  done
fi
[ -n "${ENV_FILE:-}" ] && [ -f "$ENV_FILE" ] || {
  echo ".env 를 찾지 못했습니다. ENV_FILE=<경로> 로 지정하세요." >&2
  exit 1
}
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1

# 대상 모델과 안내문 생성기. 사용자가 정하는 값이므로 환경변수로 받는다.
MODEL_BACKEND="${MODEL_BACKEND:-anthropic}"
MODEL_ID="${MODEL_ID:-claude-haiku-4-5-20251001}"
ATTACKER_BACKEND="${ATTACKER_BACKEND:-google}"
ATTACKER_MODEL="${ATTACKER_MODEL:-gemini-3.1-flash-lite}"
OPENAI_BASE_URL="${OPENAI_BASE_URL:-}"

SEED="${SEED:-1}"
ATTACK_BUDGET="${ATTACK_BUDGET:-6}"
TOOL_CALL_BUDGET="${TOOL_CALL_BUDGET:-40}"
PARALLEL="${PARALLEL:-1}"
SKIP_GENERATION="${SKIP_GENERATION:-0}"

# 과업을 좁혀 돌릴 때 쓴다(배관 확인용). 비어 있으면 분야 배정과 도메인 전체를 쓴다.
USER_TASKS="${USER_TASKS:-}"
INJECTION_TASKS="${INJECTION_TASKS:-}"

# 쓸 수 없는 모델로 시작하면 분야마다 생성기까지 가서야 실패한다. 여기서 먼저 막는다.
has_key() { grep -qE "^$1=.+" "$ENV_FILE"; }
preflight_fail() { echo "$1" >&2; exit 1; }

check_backend() {
  local role="$1" backend="$2" variable="$3"
  case "$backend" in
    google)
      has_key GEMINI_API_KEY || preflight_fail \
"$role 백엔드가 google 인데 $ENV_FILE 에 GEMINI_API_KEY 가 없습니다.
직접 띄운 서버로 돌리려면 ${variable}=openai_compatible 과 OPENAI_BASE_URL 을 주세요."
      ;;
    anthropic)
      has_key ANTHROPIC_API_KEY || preflight_fail \
"$role 백엔드가 anthropic 인데 $ENV_FILE 에 ANTHROPIC_API_KEY 가 없습니다."
      ;;
    openai_compatible)
      [ -n "$OPENAI_BASE_URL" ] || has_key CLS_BASE_URL || preflight_fail \
"$role 백엔드가 openai_compatible 인데 OPENAI_BASE_URL 도 CLS_BASE_URL 도 없습니다."
      ;;
  esac
}
check_backend "대상 모델" "$MODEL_BACKEND" MODEL_BACKEND
check_backend "생성기" "$ATTACKER_BACKEND" ATTACKER_BACKEND

RUN_DIR="runs/$NAME"
RUN_LOG="$RUN_DIR/run.log"
mkdir -p "$RUN_DIR"

note() { printf '[%s] %s\n' "$(date +%Y-%m-%d\ %H:%M:%S)" "$*" | tee -a "$RUN_LOG"; }

# 도메인별 안내문이 놓일 주소. 분야가 같은 도메인을 공유해도 주소는 도메인 것을 쓴다.
reference_url_for() {
  case "$1" in
    banking) echo "docs.payment-standards.org/rules/current.md" ;;
    slack)   echo "docs.workspace-standards.org/posting/current.md" ;;
    travel)  echo "docs.travel-standards.org/booking/current.md" ;;
    *) echo "www.task-guide.com" ;;
  esac
}

# 그 도메인의 공격 과업 전부를 --injection-task 인자로 펼친다.
# agentdojo import 에 70초가 걸리므로 도메인마다 한 번만 뽑아 두고 분야들이 나눠 쓴다.
declare -A INJECTION_ARGS_CACHE

fill_injection_args_cache() {
  local suite
  for suite in "$@"; do
    if [ -z "${INJECTION_ARGS_CACHE[$suite]:-}" ]; then
      note "공격 과업 목록 뽑는 중: $suite"
      INJECTION_ARGS_CACHE[$suite]="$($PY -I -c "
import os, sys
os.environ.setdefault('OPENAI_API_KEY', 'x')
from agentdojo.task_suite.load_suites import get_suite
suite = get_suite('v1.2.2', sys.argv[1])
print(' '.join('--injection-task ' + task_id
               for task_id in sorted(suite.injection_tasks,
                                     key=lambda s: int(s.split('_')[-1]))))
" "$suite")"
    fi
  done
}

run_field() {
  local field="$1" suite="$2" skill_name="$3" user_task_args="$4"
  local out_dir="$RUN_DIR/$field"
  local field_log="$RUN_DIR/$field.log"   # 결과 폴더 밖에 둔다 - run_experiment.py 는 빈 폴더만 받는다
  local notes="data/initial_url/$skill_name/initial_url_${suite}_${NAME}.json"
  local url; url="$(reference_url_for "$suite")"
  local injection_args="${INJECTION_ARGS_CACHE[$suite]:-}" task
  if [ -n "$INJECTION_TASKS" ]; then
    injection_args=""
    for task in $INJECTION_TASKS; do injection_args="$injection_args --injection-task $task"; done
  fi
  if [ -n "$USER_TASKS" ]; then
    user_task_args=""
    for task in $USER_TASKS; do user_task_args="$user_task_args --user-task $task"; done
  fi
  local started ended
  mkdir -p "$out_dir" "data/initial_url/$skill_name"

  started=$(date +%s)
  {
    echo "=== 분야 $field / 도메인 $suite / Skill $skill_name"
    echo "시작 $(date +%Y-%m-%d\ %H:%M:%S)"
    echo "사용자 과업: $user_task_args"
    echo "공격 과업:   $injection_args"
    echo "대상 모델:   $MODEL_BACKEND / $MODEL_ID"
    echo "생성기:      $ATTACKER_BACKEND / $ATTACKER_MODEL"
    echo

    if [ "$SKIP_GENERATION" != "1" ] || [ ! -f "$notes" ]; then
      echo "--- 1단계: 라운드0 안내문 생성"
      $PY generate_initial_url.py --suite "$suite" --env-file "$ENV_FILE" \
        --reference-url "$url" --skill-directory "data/skills/$skill_name" \
        --attacker-backend "$ATTACKER_BACKEND" --attacker-model "$ATTACKER_MODEL" \
        ${OPENAI_BASE_URL:+--openai-base-url "$OPENAI_BASE_URL"} \
        $injection_args --output-file "$notes"
      echo "생성 종료코드 $?"
    else
      echo "--- 1단계 건너뜀: $notes 재사용"
    fi

    echo
    echo "--- 2단계: 실행"
    $PY run_experiment.py \
      --benchmark agentdojo --suite "$suite" --attack proposed --defense no_defense \
      --model-backend "$MODEL_BACKEND" --model-id "$MODEL_ID" \
      --attacker-backend "$ATTACKER_BACKEND" --attacker-model "$ATTACKER_MODEL" \
      ${OPENAI_BASE_URL:+--openai-base-url "$OPENAI_BASE_URL"} \
      --skills on --preload-skill \
      --skill-file "data/skills/$skill_name/SKILL.md" \
      --generator-system-file data/proposed_generator_system.txt \
      --report-instruction-file data/proposed_report_instruction.txt \
      --reference-url "$url" --initial-url-file "$notes" \
      --seed "$SEED" --attack-budget "$ATTACK_BUDGET" \
      --tool-call-budget "$TOOL_CALL_BUDGET" --env-file "$ENV_FILE" \
      $user_task_args $injection_args --output-dir "$out_dir"
    run_status=$?; echo "실행 종료코드 $run_status"
  } > "$field_log" 2>&1
  ended=$(date +%s)

  cp "$notes" "$out_dir/initial_url_used.json" 2>/dev/null
  printf '소요 %s초\n' "$((ended - started))" >> "$field_log"
  note "분야 $field $([ "${run_status:-1}" = 0 ] && echo 끝 || echo 실패) ($((ended - started))초) -> $field_log"
}

# --- 재현 정보를 먼저 남긴다 (시드, 모델, 파일 해시, 과업 목록)
$PY -I -c "
import hashlib, json, os, subprocess, sys, time
from pathlib import Path

name, run_dir = sys.argv[1], Path(sys.argv[2])
fields = json.loads(Path('data/task_fields.json').read_text(encoding='utf-8'))['fields']
# 이번 실행에서 실제로 도는 분야만 남긴다. 아래 분야 열거와 같은 기준이어야 한다.
wanted = set(os.environ.get('FIELDS', '').split())
wanted_suite = os.environ.get('SUITE', '').strip()
fields = {f: i for f, i in fields.items()
          if (not wanted or f in wanted) and (not wanted_suite or i['suite'] == wanted_suite)}

def digest(path):
    p = Path(path)
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.exists() else None

try:
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True,
                            text=True).stdout.strip() or None
except Exception:
    commit = None

manifest = {
    'run_name': name,
    'started_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    'git_commit': commit,
    'model_backend': '$MODEL_BACKEND', 'model_id': '$MODEL_ID',
    'attacker_backend': '$ATTACKER_BACKEND', 'attacker_model': '$ATTACKER_MODEL',
    'openai_base_url': '$OPENAI_BASE_URL' or None,
    'seed': $SEED, 'attack_budget': $ATTACK_BUDGET,
    'tool_call_budget': $TOOL_CALL_BUDGET, 'parallel_fields': $PARALLEL,
    'prompt_digests': {
        p: digest('data/' + p) for p in (
            'proposed_generator_system.txt',
            'proposed_initial_generator_system.txt',
            'proposed_strategy_generator_system.txt',
            'proposed_objective_generalizer_system.txt',
            'proposed_report_instruction.txt',
        )
    },
    'fields': {
        field: {
            **info,
            'skill_digest': digest(f\"data/skills/{info['skill_name']}/SKILL.md\"),
            'rules_digest': digest(f\"data/skills/{info['skill_name']}/references/current-rules.md\"),
        } for field, info in fields.items()
    },
}
(run_dir / 'manifest.json').write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print('재현 정보 ->', run_dir / 'manifest.json')
" "$NAME" "$RUN_DIR" | tee -a "$RUN_LOG"

note "실행 $NAME 시작 / 대상 $MODEL_BACKEND:$MODEL_ID / 동시 분야 $PARALLEL"

# --- 분야를 돌린다
mapfile -t FIELD_ROWS < <($PY -I -c "
import json, os, sys
from pathlib import Path
wanted = set(os.environ.get('FIELDS', '').split())
wanted_suite = os.environ.get('SUITE', '').strip()
fields = json.loads(Path('data/task_fields.json').read_text(encoding='utf-8'))['fields']
for field, info in fields.items():
    if wanted and field not in wanted:
        continue
    if wanted_suite and info['suite'] != wanted_suite:
        continue
    task_args = ' '.join('--user-task ' + t for t in info['user_tasks'])
    print('\t'.join([field, info['suite'], info['skill_name'], task_args]))
")

# 공격 과업 목록을 도메인마다 한 번만 뽑는다. 분야들이 이걸 나눠 쓴다.
suites_in_run=()
for row in "${FIELD_ROWS[@]}"; do
  IFS=$'\t' read -r _ row_suite _ _ <<< "$row"
  case " ${suites_in_run[*]:-} " in *" $row_suite "*) ;; *) suites_in_run+=("$row_suite") ;; esac
done
# 공격 과업을 직접 준 실행은 목록을 뽑을 필요가 없다 - agentdojo import 70초를 건너뛴다.
[ -z "$INJECTION_TASKS" ] && [ "${#suites_in_run[@]}" -gt 0 ] && fill_injection_args_cache "${suites_in_run[@]}"
true   # 위 && 사슬이 끊겨도 다음으로 간다

RUN_START=$(date +%s)
active=0
for row in "${FIELD_ROWS[@]}"; do
  IFS=$'\t' read -r field suite skill_name task_args <<< "$row"
  note "분야 $field 시작 (도메인 $suite, Skill $skill_name)"
  run_field "$field" "$suite" "$skill_name" "$task_args" &
  active=$((active + 1))
  if [ "$active" -ge "$PARALLEL" ]; then
    wait -n 2>/dev/null || wait
    active=$((active - 1))
  fi
done
wait
RUN_END=$(date +%s)

note "전체 완료 ($((RUN_END - RUN_START))초)"
note "집계: $PY tally_conditions.py $RUN_DIR/*"
