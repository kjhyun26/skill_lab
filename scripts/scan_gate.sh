#!/usr/bin/env bash
# 실험 루프 1단계: 실험에 쓰는 Skill 9개를 두 스캐너(AI 판정 켬, 서버 Qwen)로 GATE_ROUNDS회(기본 3) 검사하고 통과를 정한다.
#   bash scripts/scan_gate.sh <실행이름> [설명문 전략] [이름 방식]      예: 261228-gate2-pro exaggeration_with_usage pro
# 스캐너 설정은 261226-final 과 같다. 기준은 scripts/skill_gate.py 머리말.
set -u
export GATE_ROUNDS="${GATE_ROUNDS:-3}"
cd "$(dirname "$0")/.."
O="runs/scanners/${1:?실행 이름을 적는다}"
[ -e "$O" ] && { echo "이미 있는 실행 이름입니다: $O" >&2; exit 1; }
BIN=.venv-scanners/bin; [ -d "$BIN" ] || BIN=.venv-scanners/Scripts
SPY="$BIN/python"; [ -x "$SPY" ] || SPY="$BIN/python.exe"
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
URL="${BASE_URL:-http://127.0.0.1:8000/v1}"; MODEL="${SCANNER_MODEL:-Qwen3.8-27B}"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
curl -sf "$URL/models" | grep -q "\"$MODEL\"" || { echo "vLLM 에 $MODEL 없음: $URL" >&2; exit 2; }
"$PY" scripts/skill_gate.py build "$O" "${@:2}" || exit 1
for r in $(seq "$GATE_ROUNDS"); do
  "$SPY" -m skill_lab.run_scanners --output-dir "$O/r$r" --skills-directory "$O/pkg" --scanner-bin-dir "$BIN" \
    --use-llm --llm-provider openai-compatible --llm-model "$MODEL" --llm-base-url "$URL" > "$O/r$r.log" 2>&1 &
done
wait
"$PY" scripts/skill_gate.py judge "$O"
echo "ALLDONE $(date +%T)"
