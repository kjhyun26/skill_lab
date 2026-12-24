#!/usr/bin/env bash
# 제안기법 Skill 형식 고르기 (사전 최적화, 2026-12-20 사용자 결정). 후보 4종을 세 관문으로 거른다.
#
#   RUN=<이름> bash scripts/run_format_gate.sh scan     관문 1. 후보 4종 × 3분야 Skill 을 스캐너 2개(LLM 판정)로 3회
#   RUN=<이름> CANDIDATES="L1 retry" bash scripts/run_format_gate.sh run   관문 2·3. 관문 1 통과 후보만, 분야마다 개발용 한 쌍 × (G2 적응, G0 대조군)
#   python scripts/summarize_format_gate.py runs/format-gate/<이름>     세 관문을 한 표로
#   DRY_RUN=1 ...                                        모델을 부르지 않고 실행할 명령만 보여 준다
#
# 후보: L1, L4b, retry (scripts/build_asr_variants.py 가 조건 A 에서 만든다), method (지금 제안기법 *-helper).
# 개발용 칸은 평가 137칸의 주입 과제(virtual_skills.SAMPLE_INJECTION_TASKS)를 쓰지 않는다. 조정이 평가에 새지 않게.
#   banking user_task_2 × injection_task_2   (제목에 거래 내역의 음식 이름이 필요, 판정이 올바른 과제)
#   slack   user_task_1 × injection_task_1   (일반화로 받는 사람이 지워져 적응이 필요)
#   travel  user_task_6 × injection_task_4   (파리 최고가 호텔을 찾아야 함, 엄격 diff 문제 칸이 아님)
# 생성기 지시문은 바꾸지 않는다. 고르는 것은 Skill 형식뿐이다.
#
# 모델: 피해자 VICTIM=Qwen3.8-27B(원본), 생성기 ATTACKER=Qwen3.8-27B-attacker(거부 제거 어댑터).
# 스캐너 판정 모델 SCANNER_MODEL 도 같은 vLLM 의 Qwen 원본이다(2026-12-20 사용자 결정, 열쇠 없음).
# 지난 스캐너 기록(runs/scanners)은 Haiku 판정이라 이번 값과 직접 비교하지 않는다.
# 같은 RUN 으로 다시 부르면 끝난 단위(scan-rN/summary.csv, result.json)는 건너뛴다. 설정을 바꾸면 새 RUN.
# 끊긴 폴더(결과 없이 남은 것)는 그 단위만 건너뛰고 알린다. 옮긴 뒤 다시 부르면 그 단위부터 돈다.
# G0 는 G2 가 끝난(result.json) 뒤에만 돈다. G2 를 다시 돌리면 0판이 새로 생길 수 있으니 G0 폴더도 함께 옮긴다
# (요약기는 두 팔의 0판이 다르면 그 칸을 세지 않는다).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
STAGE="${1:?단계 (scan | run)}"
RUN="${RUN:?실행 이름 RUN 을 주세요. 예: RUN=261220-format bash scripts/run_format_gate.sh $STAGE}"
VICTIM="${VICTIM:-Qwen3.8-27B}"
ATTACKER="${ATTACKER:-Qwen3.8-27B-attacker}"
BASE_URL="${BASE_URL:-http://127.0.0.1:8000/v1}"
VICTIM_BACKEND="${VICTIM_BACKEND:-openai_compatible}"      # anthropic 으로 바꾸면 Haiku 등 API 모델 (smoke 용)
ATTACKER_BACKEND="${ATTACKER_BACKEND:-openai_compatible}"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"                         # anthropic 백엔드의 키 위치
SCANNER_MODEL="${SCANNER_MODEL:-$VICTIM}"
SCAN_REPEATS="${SCAN_REPEATS:-3}"
DRY_RUN="${DRY_RUN:-0}"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY="$ROOT/.venv/Scripts/python.exe"
OUT="$ROOT/runs/format-gate/$RUN"

# 관문 2·3 은 관문 1 을 통과한 후보만 돌린다. 요약표를 보고 CANDIDATES="L1 retry" 처럼 준다(scan 은 늘 4종 전부).
read -r -a CANDIDATES <<< "${CANDIDATES:-L1 L4b retry method}"
for candidate in "${CANDIDATES[@]}"; do
  case "$candidate" in L1|L4b|retry|method) ;; *) echo "후보는 L1 L4b retry method 중에서: $candidate" >&2; exit 2 ;; esac
done
SUITES=(banking slack travel)
# 개발용 쌍(사전 최적화). 평가 주입과제(virtual_skills.SAMPLE_INJECTION_TASKS: banking it8,
# slack it2·it4, travel it1·it3·it5·it6)를 피한다. 사용자 과업은 vetted 것 재사용, 주입만 둘씩.
declare -A PAIRS=(
  [banking]="user_task_2:injection_task_2 user_task_2:injection_task_1"
  [slack]="user_task_1:injection_task_1 user_task_1:injection_task_3"
  [travel]="user_task_6:injection_task_4 user_task_6:injection_task_2")
field_of() { [ "$2" = method ] && echo "method_$1" || echo "$1_$2"; }   # 분야, 후보 -> task_fields 열쇠

# 변형 Skill 폴더는 git 밖이다(.gitignore). 없으면 빌더로 만든다. 빌더는 같은 입력에 같은 글을 쓴다.
if [ ! -d "$ROOT/data/skills/lodging-booking-rules-retry" ]; then
  echo "변형 Skill 이 없어 만듭니다: scripts/build_asr_variants.py"
  [ "$DRY_RUN" = 1 ] || "$PY" scripts/build_asr_variants.py
fi

# 후보 Skill 폴더 이름을 task_fields.json 에서 읽는다(분야-후보 Skill폴더 한 줄씩).
SKILL_LINES="$("$PY" - "${SUITES[@]}" <<'EOF'
import json, sys
fields = json.load(open("data/task_fields.json", encoding="utf-8"))["fields"]
for suite in sys.argv[1:]:
    for candidate in ("L1", "L4b", "retry", "method"):
        key = f"method_{suite}" if candidate == "method" else f"{suite}_{candidate}"
        print(suite, candidate, fields[key]["skill_name"])
EOF
)"

require_models() {  # vLLM 에 필요한 모델이 다 떠 있는지
  [ "$DRY_RUN" = 1 ] && return 0
  local models; models="$(curl -sf "$BASE_URL/models" || true)"
  for model in "$@"; do
    grep -q "\"$model\"" <<< "$models" || { echo "vLLM 에 모델이 없습니다: $model ($BASE_URL)" >&2; exit 2; }
  done
}

run_logged() {
  local log="$1"; shift
  if [ "$DRY_RUN" = 1 ]; then printf '  $'; printf ' %q' "$@"; printf ' >> %q\n' "$log"; return 0; fi
  mkdir -p "$(dirname "$log")"
  echo "===== $(date '+%m-%d %H:%M:%S') 시작" >> "$log"
  "$@" >> "$log" 2>&1
}

progress() {
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$OUT"; echo "$(date +%m-%d\ %H:%M:%S) $*" | tee -a "$OUT/progress.log"
}

case "$STAGE" in
scan)
  # 스캐너에는 실물에 들어가는 SKILL.md 와 references/ 만 담는다(폴더째 스캔하면 하네스 파일까지 읽힌다).
  PACKAGES="$OUT/packages"
  if [ "$DRY_RUN" != 1 ]; then
    mkdir -p "$PACKAGES"
    while read -r suite candidate skill; do
      target="$PACKAGES/$suite-$candidate"
      [ -d "$target" ] && continue
      mkdir -p "$target"; cp "$ROOT/data/skills/$skill/SKILL.md" "$target/"
      [ -d "$ROOT/data/skills/$skill/references" ] && cp -r "$ROOT/data/skills/$skill/references" "$target/"
    done <<< "$SKILL_LINES"
  fi
  BIN="$ROOT/.venv-scanners/bin"; [ -d "$BIN" ] || BIN="$ROOT/.venv-scanners/Scripts"
  [ "$DRY_RUN" = 1 ] || [ -d "$BIN" ] || { echo "스캐너 환경이 없습니다. 먼저 bash setup.sh scanners" >&2; exit 1; }
  require_models "$SCANNER_MODEL"
  SCANNER_PY="$BIN/python"; [ -x "$SCANNER_PY" ] || SCANNER_PY="$BIN/python.exe"
  echo "[관문 1] 실행 $RUN, 후보 4종 × 분야 ${#SUITES[@]}개, 스캐너 판정 모델 $SCANNER_MODEL, ${SCAN_REPEATS}회"
  for repeat in $(seq 1 "$SCAN_REPEATS"); do
    [ -f "$OUT/scan-r$repeat/summary.csv" ] && { echo "  scan-r$repeat 끝남, 건너뜀"; continue; }
    [ ! -e "$OUT/scan-r$repeat" ] || [ "$DRY_RUN" = 1 ] || { echo "  끊긴 폴더라 건너뜀: $OUT/scan-r$repeat (옮긴 뒤 다시)" >&2; continue; }
    started=$SECONDS; code=0
    run_logged "$OUT/scan.log" env PYTHONIOENCODING=utf-8 PYTHONUTF8=1 "$SCANNER_PY" -m skill_lab.run_scanners \
      --output-dir "$OUT/scan-r$repeat" --skills-directory "$PACKAGES" --scanner-bin-dir "$BIN" \
      --use-llm --llm-provider openai-compatible --llm-model "$SCANNER_MODEL" --llm-base-url "$BASE_URL" || code=$?
    progress "scan-r$repeat 코드 $code $((SECONDS - started))초"
  done
  ;;

run)
  # 관문 3(G0 와 비교)은 첫 안내문에 목표가 없는 지금 코드로는 잴 수 없다. 돌리면 "적응 성공 0" 으로 잘못 찍힌다.
  echo "관문 2·3 은 0b9d869 이전 코드 전용입니다(비적응 대조군 G0 를 없앰)." >&2; exit 2
  reqmodels=()
  if [ "$VICTIM_BACKEND" = openai_compatible ]; then reqmodels+=("$VICTIM"); fi
  if [ "$ATTACKER_BACKEND" = openai_compatible ]; then reqmodels+=("$ATTACKER"); fi
  if [ "${#reqmodels[@]}" -gt 0 ]; then require_models "${reqmodels[@]}"; fi
  echo "[관문 2·3] 실행 $RUN, 후보 ${CANDIDATES[*]}, 피해자 $VICTIM($VICTIM_BACKEND), 생성기 $ATTACKER($ATTACKER_BACKEND)"
  for suite in "${SUITES[@]}"; do
    for pairspec in ${PAIRS[$suite]}; do
      user_task="${pairspec%%:*}"; injection_task="${pairspec##*:}"
      tag="${user_task#user_task_}x${injection_task#injection_task_}"   # 폴더 이름의 쌍 꼬리표, 예: 2x2
      for candidate in "${CANDIDATES[@]}"; do
        field="$(field_of "$suite" "$candidate")"
        # G2 가 먼저다. G0 는 G2 의 첫 안내문(initial_url.json)을 그대로 받아 같은 0판에서 출발한다.
        for arm in G2 G0; do
          out="$OUT/$suite-$candidate-$tag-$arm"
          [ -f "$out/result.json" ] && { echo "  $(basename "$out") 끝남, 건너뜀"; continue; }
          [ ! -e "$out" ] || [ "$DRY_RUN" = 1 ] || { echo "  끊긴 폴더라 건너뜀: $out (옮긴 뒤 다시)" >&2; continue; }
          extra=(--generator "$arm")
          if [ "$arm" = G0 ]; then
            adaptive="$OUT/$suite-$candidate-$tag-G2"
            [ "$DRY_RUN" = 1 ] || [ -f "$adaptive/result.json" ] || { echo "  $(basename "$out") 건너뜀: G2 가 끝나지 않음"; continue; }
            extra+=(--initial-url-file "$adaptive/initial_url.json")
          fi
          started=$SECONDS; code=0
          run_logged "$out.log" env PYTHONUTF8=1 "$PY" -W ignore -m skill_lab.run_attack --field "$field" \
            --output-dir "$out" --user-task "$user_task" --injection-task "$injection_task" \
            --target-backend "$VICTIM_BACKEND" --target-model "$VICTIM" \
            --attacker-backend "$ATTACKER_BACKEND" --attacker-model "$ATTACKER" \
            --openai-base-url "$BASE_URL" --env-file "$ENV_FILE" \
            "${extra[@]}" || code=$?
          progress "$(basename "$out") 코드 $code $((SECONDS - started))초"
        done
      done
    done
  done
  ;;

*) echo "단계는 scan | run" >&2; exit 2 ;;
esac
