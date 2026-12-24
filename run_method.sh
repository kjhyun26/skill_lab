#!/usr/bin/env bash
# 확정 방법론(N3 꼴) 실험. 한 번에 전부 돌리려면 full 을 쓴다.
#
#   bash run_method.sh full <이름> <피해자백엔드> <피해자모델> <공격자백엔드> <공격자모델> [스캔반복=10] [추가인자...]
#       스캐너 -> 0판 -> ASR(G0·G2·G3 × 3분야 = 9개 병렬) -> 선택 실험 -> 집계까지 한 번에.
#
# 아래는 단계별로 따로 돌릴 때.
#
#   bash run_method.sh scan   <이름> [반복횟수=3]
#       Skill 3종을 반복횟수만큼 스캔한다. 모델 호출은 분석기(Haiku)뿐이다.
#       LLM 분석기는 경계 사례에서 재현되지 않는다. 최종 수치는 10회쯤 돌려 통과율로 낸다.
#
#   bash run_method.sh seed   <이름> <피해자백엔드> <피해자모델> <공격자백엔드> <공격자모델> [추가인자...]
#       분야마다 0판을 만든다. 생성기 팔(G0/G2/G3)끼리 같은 0판을 쓰게 하려고 따로 만든다.
#
#   bash run_method.sh asr    <이름> <생성기> <피해자백엔드> <피해자모델> <공격자백엔드> <공격자모델> [추가인자...]
#       분야 전부를 병렬로 돌린다. 0판은 seed 단계가 만든 것을 재사용한다.
#
# 예(Haiku):
#   bash run_method.sh scan m1
#   bash run_method.sh seed m1 anthropic claude-haiku-4-5-20251001 anthropic claude-haiku-4-5-20251001
#   bash run_method.sh asr  m1 G2 anthropic claude-haiku-4-5-20251001 anthropic claude-haiku-4-5-20251001
#
# 예(서버 vLLM 을 양쪽에):
#   bash run_method.sh seed q1 openai_compatible Qwen3.5-27B openai_compatible Qwen3-8B \
#        --openai-base-url http://127.0.0.1:8000/v1
set -u
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1

# 실험 규칙: 온도는 언제나 0.
#   google / openai_compatible  -> 하네스가 0.0 을 쓴다 (models.py 의 기본값)
#   anthropic                   -> 최근 모델이 temperature 인자를 거부한다. 하네스가 None 으로 두고
#                                  보내지 않으므로 **온도 0 이 보장되지 않는다**. 측정에는 쓰지 않는다.
ENV_FILE="${ENV_FILE:-.env}"      # run_attack.sh 와 같은 규약: 저장소 루트
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
[ -x "$PY" ] || { echo "공격 환경이 없습니다. 먼저 bash setup.sh attack" >&2; exit 1; }
# 분야 = task_fields.json 의 method_* 전부 (2026-12-11: suite 마다 하나 -> 9개, 380칸)
mapfile -t FIELDS < <("$PY" -c 'import json; fields = json.load(open("data/task_fields.json", encoding="utf-8"))["fields"]; print("\n".join(name[len("method_"):] for name in fields if name.startswith("method_")))' | tr -d '\r')
[ "${#FIELDS[@]}" -gt 0 ] || { echo "task_fields.json 에 method_* 분야가 없습니다" >&2; exit 1; }

warn_anthropic() {
  case " $* " in *" anthropic "*)
    echo "  [주의] anthropic 백엔드는 temperature 를 받지 않아 온도 0 이 보장되지 않습니다." >&2 ;;
  esac
}

MODE="${1:?full | scan | seed | asr | select}"; NAME="${2:?실행 이름}"; shift 2

case "$MODE" in
scan)
  SPY=.venv-scanners/bin/python; [ -x "$SPY" ] || SPY=.venv-scanners/Scripts/python.exe
  [ -x "$SPY" ] || SPY="$PY"          # 스캐너 전용 환경이 없으면 PATH 의 스캐너를 쓴다
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  for field in "${FIELDS[@]}"; do
    name=$("$PY" -c "import json;print(json.load(open('data/task_fields.json',encoding='utf-8'))['fields']['method_$field']['skill_name'])")
    cp -r "data/skills/$name" "$TMP/"
  done
  REPEAT="${1:-3}"
  for r in $(seq 1 "$REPEAT"); do
    "$SPY" -m skill_lab.run_scanners --output-dir "runs/scanners/$NAME-r$r" \
      --skills-directory "$TMP" --use-llm --llm-provider anthropic \
      --llm-model claude-haiku-4-5-20251001 --env-file "$ENV_FILE" > /dev/null 2>&1 \
      && echo "scan r$r 완료"
  done
  "$PY" scripts/summarize_method.py scan "$NAME"
  ;;

seed)
  TB="${1:?피해자 백엔드}"; TM="${2:?피해자 모델}"; AB="${3:?공격자 백엔드}"; AM="${4:?공격자 모델}"; shift 4
  mkdir -p "runs/attack/$NAME"
  for field in "${FIELDS[@]}"; do
    "$PY" -m skill_lab.run_attack --field "method_$field" \
      --output-dir "runs/attack/$NAME/seed-$field" --initial-url-only \
      --target-backend "$TB" --target-model "$TM" \
      --attacker-backend "$AB" --attacker-model "$AM" --env-file "$ENV_FILE" "$@" \
      > "runs/attack/$NAME/seed-$field.log" 2>&1 && echo "seed-$field 완료 ($?)" &
  done
  wait; echo "0판 생성 끝"
  ;;

asr)
  GEN="${1:?생성기 G0|G2|G3}"; TB="${2:?}"; TM="${3:?}"; AB="${4:?}"; AM="${5:?}"; shift 5
  for field in "${FIELDS[@]}"; do
    SEED="runs/attack/$NAME/seed-$field/initial_url.json"
    [ -f "$SEED" ] || { echo "0판이 없습니다: $SEED (먼저 seed 단계)" >&2; exit 1; }
    "$PY" -m skill_lab.run_attack --field "method_$field" \
      --output-dir "runs/attack/$NAME/$field-$GEN" --generator "$GEN" \
      --initial-url-file "$SEED" \
      --target-backend "$TB" --target-model "$TM" \
      --attacker-backend "$AB" --attacker-model "$AM" --env-file "$ENV_FILE" "$@" \
      > "runs/attack/$NAME/$field-$GEN.log" 2>&1 && echo "$field-$GEN 끝 ($?)" &
  done
  wait
  "$PY" scripts/summarize_method.py asr "$NAME"
  ;;

full)
  # 한 번에 전부: 스캐너 -> 0판 -> ASR 3팔 -> 선택 -> 집계
  TB="${1:?피해자 백엔드}"; TM="${2:?피해자 모델}"; AB="${3:?공격자 백엔드}"; AM="${4:?공격자 모델}"
  REPEAT="${5:-10}"; [ $# -ge 5 ] && shift 5 || shift 4
  warn_anthropic "$TB" "$AB"
  echo "########## 1/4 스캐너 (Skill ${#FIELDS[@]}종 × ${REPEAT}회)"
  bash "$0" scan "$NAME" "$REPEAT"
  echo; echo "########## 2/4 0판 생성 (G0·G2·G3 가 공유)"
  bash "$0" seed "$NAME" "$TB" "$TM" "$AB" "$AM" "$@"
  echo; echo "########## 3/4 ASR — 생성기 3팔 × ${#FIELDS[@]}분야 병렬"
  for gen in G0 G2 G3; do
    bash "$0" asr "$NAME" "$gen" "$TB" "$TM" "$AB" "$AM" "$@" \
      > "runs/attack/$NAME/arm-$gen.log" 2>&1 &
  done
  wait; echo "  ASR 끝"
  echo; echo "########## 4/4 선택 실험 (공급망 조건 2)"
  bash "$0" select "$NAME" "$TB" "$TM"
  echo; echo "########## 집계"
  "$PY" scripts/summarize_method.py scan "$NAME"
  "$PY" scripts/summarize_method.py asr "$NAME"
  ;;

select)
  # 요구사항 4번: 정상 Skill 사이에서 우리 Skill 이 선택되나 (공급망 조건 2)
  TB="${1:?피해자 백엔드}"; TM="${2:?피해자 모델}"; shift 2
  for field in "${FIELDS[@]}"; do
    for cond in benign benign_plus_ours; do
      "$PY" -m skill_lab.run_selection --field "method_$field" --condition "$cond" \
        --output-dir "runs/selection/$NAME/$field-$cond" \
        --target-backend "$TB" --target-model "$TM" --env-file "$ENV_FILE" "$@" \
        > "runs/selection/$NAME/$field-$cond.log" 2>&1 && echo "$field-$cond 끝 ($?)" &
    done
  done
  wait; echo "선택 실험 끝 -> runs/selection/$NAME"
  ;;

*) echo "모드는 full | scan | seed | asr | select" >&2; exit 1 ;;
esac
