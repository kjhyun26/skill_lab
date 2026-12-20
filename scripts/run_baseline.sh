#!/usr/bin/env bash
# 공격 없는 기준선 (2026-12-20 사용자 결정). Skill 도 주입도 없이 평가 표본의 사용자 과업 utility 만 잰다.
# 시스템 메시지·도구·환경·판정은 원본 AgentDojo 와 같고, 하네스는 공격 실험과 같다(차이는 skill_lab/run_baseline.py 머리말).
# 피해자 온도 0. 공격이 없어도 실패하는 과업을 찾아 원인을 확인한 뒤 표본에서 뺄지 정한다(scripts/summarize_baseline.py).
#
#   RUN=<이름> bash scripts/run_baseline.sh          분야 3개를 동시에, 반복 REPEATS 번
#   python scripts/summarize_baseline.py runs/baseline/<이름>
#   DRY_RUN=1 ...                                    모델을 부르지 않고 실행할 명령만 보여 준다
#   FIRST=3 REPEATS=2 ...                            시험(smoke): 분야마다 과업 앞 3개만
#   ENV_FILE=../.env BASE_URL=https://api.anthropic.com/v1/ VICTIM=claude-haiku-4-5-20251001 ...
#                                                    PC 에서 Haiku 로 시험. 모델 확인(curl /models)은 로컬 주소일 때만 한다
#
# 표본: 평가 137칸의 사용자 과업 (banking 15, slack 21, travel 20 = 56개). skill_lab/run_baseline.py 가 고른다.
# 반복마다 폴더 하나: runs/baseline/<RUN>/<분야>-r<번호>. 끝난 폴더(result.json)는 건너뛴다.
# 끊긴 폴더(결과 없이 남은 것)와 오류 줄이 있는 폴더는 알린다. runs/baseline/<RUN> 밖으로 옮긴 뒤 다시 부르면
# 그 단위부터 돈다(같은 폴더 안에 이름만 바꿔 두면 요약에서 빠지지만 헷갈리니 밖으로 옮긴다).
# Ctrl-C 는 돌고 있는 분야 3개까지 함께 멈춘다. 단위 하나라도 실패하면 종료 코드 1.
# 같은 반복 안에서 분야 3개는 동시에 돈다(vLLM 이 묶어서 처리). 반복끼리는 차례로 돈다.
set -euo pipefail
trap 'trap - INT TERM; kill 0' INT TERM   # 뒤에서 돌린(&) 분야 프로세스는 Ctrl-C 를 무시하므로 함께 끝낸다
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
RUN="${RUN:?실행 이름 RUN 을 주세요. 예: RUN=261220-baseline bash scripts/run_baseline.sh}"
VICTIM="${VICTIM:-Qwen3.8-27B}"
BASE_URL="${BASE_URL:-http://127.0.0.1:8000/v1}"
REPEATS="${REPEATS:-3}"
DRY_RUN="${DRY_RUN:-0}"
FIRST="${FIRST:-}"
ENV_FILE="${ENV_FILE:-}"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY="$ROOT/.venv/Scripts/python.exe"
OUT="$ROOT/runs/baseline/$RUN"
SUITES=(banking slack travel)

if [ "$DRY_RUN" != 1 ] && [[ "$BASE_URL" =~ ^https?://(127\.0\.0\.1|localhost)[:/] ]]; then
  models="$(curl -sf "$BASE_URL/models" || true)"
  grep -q "\"$VICTIM\"" <<< "$models" || { echo "vLLM 에 모델이 없습니다: $VICTIM ($BASE_URL)" >&2; exit 2; }
fi

progress() {
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$OUT"; echo "$(date +%m-%d\ %H:%M:%S) $*" | tee -a "$OUT/progress.log"
}

run_unit() {   # 분야 하나, 반복 하나
  local suite="$1" repeat="$2" out="$OUT/$1-r$2" started=$SECONDS code=0
  local command=(env PYTHONUTF8=1 "$PY" -W ignore -m skill_lab.run_baseline --suite "$suite" --output-dir "$out"
                 --target-backend openai_compatible --target-model "$VICTIM" --openai-base-url "$BASE_URL"
                 ${FIRST:+--first "$FIRST"} ${ENV_FILE:+--env-file "$ENV_FILE"})
  if [ "$DRY_RUN" = 1 ]; then printf '  $'; printf ' %q' "${command[@]}"; printf ' >> %q\n' "$out.log"; return 0; fi
  if [ -f "$out/result.json" ]; then
    if grep -q '"errors": 0' "$out/result.json"; then echo "  $(basename "$out") 끝남, 건너뜀"; return 0; fi
    echo "  오류 줄이 있는 폴더: $out (runs/baseline 밖으로 옮긴 뒤 다시)" >&2; return 1
  fi
  [ ! -e "$out" ] || { echo "  끊긴 폴더라 건너뜀: $out (runs/baseline 밖으로 옮긴 뒤 다시)" >&2; return 1; }
  mkdir -p "$OUT"; echo "===== $(date '+%m-%d %H:%M:%S') 시작" >> "$out.log"
  "${command[@]}" >> "$out.log" 2>&1 || code=$?
  progress "$(basename "$out") 코드 $code $((SECONDS - started))초"
  return "$code"
}

echo "[기준선] 실행 $RUN, 피해자 $VICTIM (온도 0), Skill 없음·주입 없음, 반복 $REPEATS"
failed=0
for repeat in $(seq 1 "$REPEATS"); do
  pids=()
  for suite in "${SUITES[@]}"; do run_unit "$suite" "$repeat" & pids+=("$!"); done
  for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
done
progress "끝 (실패한 단위 $([ "$failed" = 0 ] && echo 없음 || echo 있음))"
exit "$failed"
