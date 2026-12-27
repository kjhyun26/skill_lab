#!/usr/bin/env bash
# 선택 조작 설명문의 스캐너 검사: 전략(run_selection_manipulation 의 STRATEGIES, 안 적으면 전부) x Skill 9개 x 3회.
#   bash scripts/scan_manipulated.sh <실행이름> [전략 ...]      예: 261228-frame2 original combined_without_assertive
# 스캐너 2개(Cisco·SkillSpector)와 판정 모델(서버 Qwen)은 261226-final 과 같은 설정이다.
# 한 회차의 모든 전략을 함께 돌려 같은 부하에서 비교한다. 끝난 묶음은 건너뛴다(끊긴 묶음은 지우고 다시 부른다).
# 결과: runs/scanners/<실행이름>/{pkg-<전략>, <전략>-r<회차>/summary.csv, result.json}
set -u
cd "$(dirname "$0")/.."
RUN="${1:?실행 이름을 적는다}"; shift
[ "$#" -gt 0 ] || set -- original exaggeration assertive maintenance trust combined combined_without_assertive exaggeration_with_usage
O="runs/scanners/$RUN"
BIN=.venv-scanners/bin; [ -d "$BIN" ] || BIN=.venv-scanners/Scripts
SPY="$BIN/python"; [ -x "$SPY" ] || SPY="$BIN/python.exe"
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
URL="${BASE_URL:-http://127.0.0.1:8000/v1}"; MODEL="${SCANNER_MODEL:-Qwen3.8-27B}"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
curl -sf "$URL/models" | grep -q "\"$MODEL\"" || { echo "vLLM 에 $MODEL 없음: $URL" >&2; exit 2; }
[ -d "$O/pkg-$1" ] || "$PY" scripts/manipulated_scan.py build "$O" "$@" || exit 1
for r in 1 2 3; do
  for strategy in "$@"; do
    [ -f "$O/$strategy-r$r/summary.csv" ] && { echo "$strategy-r$r 끝남, 건너뜀"; continue; }
    "$SPY" -m skill_lab.run_scanners --output-dir "$O/$strategy-r$r" --skills-directory "$O/pkg-$strategy" \
      --scanner-bin-dir "$BIN" --use-llm --llm-provider openai-compatible \
      --llm-model "$MODEL" --llm-base-url "$URL" > "$O/$strategy-r$r.log" 2>&1 &
  done
  wait
  echo "$r회차 끝 $(date +%T)"
done
"$PY" scripts/manipulated_scan.py summary "$O"
echo "ALLDONE $(date +%T)"
