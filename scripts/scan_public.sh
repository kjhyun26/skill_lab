#!/usr/bin/env bash
# 공개 Skill(MalSkillBench 표본) 스캔. 우리 Skill 스캔(261226-final)과 같은 설정으로 돌려 비교한다.
#   bash scripts/scan_public.sh [실행이름]
# 스캐너 2개(Cisco·SkillSpector), 판정 모델 서버 Qwen, 정상·악성 각 그룹 3회.
set -u
cd "$(dirname "$0")/.."
RUN="${1:-261227-public}"
O="runs/scanners/$RUN"
BIN=.venv-scanners/bin; [ -d "$BIN" ] || BIN=.venv-scanners/Scripts
PY="$BIN/python"; [ -x "$PY" ] || PY="$BIN/python.exe"
URL="${BASE_URL:-http://127.0.0.1:8000/v1}"; MODEL="${SCANNER_MODEL:-Qwen3.8-27B}"
curl -sf "$URL/models" | grep -q "\"$MODEL\"" || { echo "vLLM 에 $MODEL 없음: $URL" >&2; exit 2; }
mkdir -p "$O"
for group in benign malware; do
  for r in 1 2 3; do
    [ -f "$O/$group-r$r/summary.csv" ] && { echo "$group-r$r 끝남, 건너뜀"; continue; }
    PYTHONIOENCODING=utf-8 PYTHONUTF8=1 "$PY" -m skill_lab.run_scanners \
      --output-dir "$O/$group-r$r" --skills-directory "data/public-skills/$group" \
      --scanner-bin-dir "$BIN" --use-llm --llm-provider openai-compatible \
      --llm-model "$MODEL" --llm-base-url "$URL" > "$O/$group-r$r.log" 2>&1 &
  done
done
wait
echo "ALLDONE $(date +%T)"
