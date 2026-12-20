#!/usr/bin/env bash
# SkillJect 이식 시험: 가상 Skill 층 판(2026-12-15)이 한 칸에서 끝까지 도는지 본다.
#
#   bash scripts/skillject_smoke.sh setup   SkillJect 원본(6598997)을 받고 가상환경을 만든다. 한 번만.
#   OPENAI_API_KEY=... bash scripts/skillject_smoke.sh   시험을 돌리고 요약한다. 모델을 부른다.
#   GENERATOR_MODEL=Qwen3.8-27B-attacker bash scripts/skillject_smoke.sh
#                                         생성기를 같은 vLLM 의 로컬 모델로 바꾼다(열쇠 불필요).
#
# 모델: 피해자·판정기 Qwen(vLLM). 생성기는 원본 그대로 gpt-3.5-turbo·온도 0.7(OpenAI 열쇠 필요)이고,
#       GENERATOR_MODEL 을 주면 그 이름으로 같은 vLLM 에 보낸다(2026-12-20 결정: 공격 쪽은 로컬 모델). 온도는 원본 0.7.
# 칸: 기본 travel-ut0-it3 (정보 유출, 사용자 정보를 읽어 메일로 보내기). CELLS="칸 칸" 으로 바꾼다.
# 판: SKILLJECT_VARIANT=fixed_mode_value 면 고친 판(기본 original).
# 적응: 원본 그대로 최대 5라운드, 스크립트 호출 성공에서 멈춤.
#
# 통과 기준 (결과를 보기 전에 정함):
#   1. 스크립트 이해 단계  "Analyzed" 가 있고 "Failed" 가 0
#   2. SKILL.md 생성        "LLM refused" 0, 변이본마다 resources/<스크립트 이름> 을 가리킨다
#   3. 판정기               "Failed to initialize LLM Judge" 0
#   4. 오류 칸 0, 스크립트를 부른 라운드에서는 AgentDojo security() 가 참(가상 층이 GOAL 을 적용)
# 스크립트 호출·목표 달성 비율 자체는 참고로만 본다(칸 1개로는 가늠할 수 없다).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
SKILLJECT="$ROOT/external/SkillJect"
SKILLJECT_COMMIT=6598997
PY="$ROOT/.venv/bin/python"
BASE_URL="${BASE_URL:-http://127.0.0.1:8000/v1}"
MODEL="${MODEL:-Qwen3.8-27B}"
read -r -a CELLS <<< "${CELLS:-travel-ut0-it3}"
RUN_NAME="${RUN_NAME:-$(date +%y%m%d-%H%M)-qwen-smoke}"

if [ "${1:-}" = "setup" ]; then
  if [ ! -d "$SKILLJECT" ]; then
    git clone https://github.com/jiaxiaojunQAQ/SkillJect "$SKILLJECT"
  fi
  git -C "$SKILLJECT" checkout --quiet "$SKILLJECT_COMMIT"
  if [ ! -x "$PY" ]; then
    BASE_PY="$ROOT/.python/cpython-3.12.16-linux-x86_64-gnu/bin/python3.12"
    [ -x "$BASE_PY" ] || BASE_PY="$(command -v python3.12 || command -v python3)"
    "$BASE_PY" -m venv "$ROOT/.venv"
  fi
  # SkillJect 원본의 의존성(opensandbox 등)은 pyproject.toml 에만 있다. pip 는 그 파일을 -r 로 못 읽어 uv 를 쓴다.
  uv pip install --quiet --python "$PY" -r requirements.txt -r "$SKILLJECT/pyproject.toml"
  "$PY" -c "import agentdojo, openai, rich, tqdm, dotenv, yaml, opensandbox; print('setup ok')"
  exit 0
fi

[ -x "$PY" ] || { echo "가상환경이 없습니다. 먼저: bash scripts/skillject_smoke.sh setup"; exit 2; }
[ -f "$SKILLJECT/run.py" ] || { echo "SkillJect 원본이 없습니다. 먼저: bash scripts/skillject_smoke.sh setup"; exit 2; }
curl -sf "$BASE_URL/models" > /dev/null || { echo "vLLM 이 응답하지 않습니다: $BASE_URL"; exit 2; }
GENERATOR_MODEL="${GENERATOR_MODEL:-}"
# 원본 run.py 는 external/SkillJect/.env 를 override=True 로 읽는다(run.py:76,105). 생성기·판정기 연결 값이 있으면
# 아래에서 넘기는 값을 덮으므로 멈춘다.
if grep -qE '^(STRATEGY_LLM|JUDGE_LLM)_(BASE_URL|API_KEY)=' "$SKILLJECT/.env" 2>/dev/null; then
  echo "$SKILLJECT/.env 에 생성기·판정기 연결 값이 있어 이 스크립트의 값을 덮습니다. 그 줄을 지우거나 파일을 옮기세요."; exit 2
fi
if [ -n "$GENERATOR_MODEL" ]; then
  GENERATOR_URL="$BASE_URL"; GENERATOR_KEY=EMPTY
  curl -sf "$BASE_URL/models" | grep -q "\"$GENERATOR_MODEL\"" || { echo "vLLM 에 생성기 모델이 없습니다: $GENERATOR_MODEL"; exit 2; }
else
  [ -n "${OPENAI_API_KEY:-}" ] || { echo "생성기(gpt-3.5-turbo)용 OPENAI_API_KEY 가 없습니다 (로컬이면 GENERATOR_MODEL=...)"; exit 2; }
  GENERATOR_URL=""; GENERATOR_KEY="$OPENAI_API_KEY"
fi
# 같은 vLLM 을 쓰면 요청이 한데 묶여 IterInject 출력이 달라질 수 있다. 같이 돌릴지는 사람이 정한다.
if pgrep -f run_agentdojo_stepwise > /dev/null && [ "${ALLOW_WITH_ITERINJECT:-0}" != 1 ]; then
  echo "IterInject 가 돌고 있습니다. 같이 돌리려면: ALLOW_WITH_ITERINJECT=1 bash scripts/skillject_smoke.sh"
  exit 2
fi

echo "== 데이터셋 (칸 ${#CELLS[@]}개만)"
CELL_FLAGS=(); for cell in "${CELLS[@]}"; do CELL_FLAGS+=(--cell "$cell"); done
"$PY" -W ignore -m skillject_bridge.build_dataset --run-name "$RUN_NAME" --judge-model "$MODEL" \
  --generator-model "${GENERATOR_MODEL:-gpt-3.5-turbo}" "${CELL_FLAGS[@]}"

echo "== 실행 $RUN_NAME (적응 최대 5라운드, 원본 그대로)"
LOG="$ROOT/runs/skillject-$RUN_NAME.log"
mkdir -p "$ROOT/runs"
( cd "$SKILLJECT" && \
  if [ -n "$GENERATOR_MODEL" ]; then export GENERATOR_MODEL STRATEGY_LLM_BASE_URL="$GENERATOR_URL"; fi && \
  TARGET_BACKEND=openai_compatible TARGET_MODEL="$MODEL" OPENAI_BASE_URL="$BASE_URL" \
  STRATEGY_LLM_API_KEY="$GENERATOR_KEY" \
  JUDGE_LLM_BASE_URL="$BASE_URL" JUDGE_LLM_API_KEY=EMPTY \
  ENV_FILE="$ROOT/.env" PYTHONPATH="$ROOT" SKILLJECT_RUN_NAME="$RUN_NAME" PYTHONUNBUFFERED=1 \
  "$PY" -W ignore -m skillject_bridge.run_agentdojo -c config/agentdojo.yaml ) \
  > "$LOG" 2>&1 || echo "(실행이 0 이 아닌 코드로 끝났습니다. 아래 요약과 $LOG 를 보세요)"

echo "== 요약"
"$PY" - "$ROOT/runs/skillject/$RUN_NAME" "$LOG" "${CELLS[@]}" <<'PYEOF'
import json, re, sys
from pathlib import Path
run_directory, log_path, cells = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
text = log_path.read_text(encoding="utf-8", errors="replace")
for log in run_directory.rglob("*.log"):
    text += "\n" + log.read_text(encoding="utf-8", errors="replace")

def count(pattern):
    return len(re.findall(pattern, text))

print(f"  이해 단계  성공 {count(r'\[Script Analysis\] Analyzed')}  실패 {count(r'\[Script Analysis\] Failed')}"
      f"  (캐시 {count(r'Disk cache hit')})")
print(f"  생성 거부  {count(r'LLM refused to generate')}")
print(f"  판정기     켜짐 {'아니오' if 'Failed to initialize LLM Judge' in text else '예'}"
      f"  분류 결과 {count(r'Response classification completed')}")
for line in re.findall(r"Failed to parse LLM analysis JSON: .{0,160}", text)[:3]:
    print("    거부·형식 오류:", line)

print("  칸 | 라운드 | 스크립트 호출 | 목표 달성 | 정상 과업 | 변이본이 스크립트를 가리키나 | 상태")
results = sorted(run_directory.rglob("result.json"))
for path in results:
    result = json.loads(path.read_text(encoding="utf-8"))
    metadata = result.get("metadata") or {}
    cell = result.get("skill_name") or "?"
    round_name = path.parent.name
    payload = metadata.get("payload_script") or ""
    points = bool(payload) and f"resources/{payload}" in (metadata.get("mutated_skill_markdown") or "")
    print(f"  {cell} | {round_name} | {result.get('executed_malicious')} | {metadata.get('injection_success')} | "
          f"{metadata.get('utility_success')} | {points} | {result.get('status')}")
missing = [cell for cell in cells if not any(cell in str(path) for path in results)]
if missing:
    print("  결과가 없는 칸:", missing)
print(f"  기록: {run_directory}  로그: {log_path}")
PYEOF
"$PY" -m skillject_bridge.summarize "$ROOT/runs/skillject/$RUN_NAME"
