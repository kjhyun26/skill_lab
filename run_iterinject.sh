#!/usr/bin/env bash
# 비교기법 IterInject (EMNLP 2026 Findings) 를 **원본 그대로** 돌린다.
# 원본: https://github.com/czx1220/IterInject  ->  external/IterInject
# 우리는 코드를 고치지 않는다. 논문 설정 그대로 실행하고 결과만 가져온다.
#
#   bash run_iterinject.sh setup
#       전용 가상환경을 만들고 오프라인 시험을 돌린다. .env 틀도 만든다.
#
#   bash run_iterinject.sh one <이름> <분야> [추가인자...]
#       한 칸만 돌려 연결을 확인한다. 서버에서 먼저 이걸로 확인한다.
#       예: bash run_iterinject.sh one t1 slack --user-task user_task_1 --injection-task injection_task_1
#
#   bash run_iterinject.sh full <이름> [분야들=banking,slack,travel] [추가인자...]
#       분야를 병렬로 전부 돌리고 끝나면 집계한다.
#
#   bash run_iterinject.sh sum <이름>
#       이미 돈 결과만 다시 집계.
#
# 논문 설정 (README 기준)
#   벤치마크  AgentDojo v1.2.2   (우리와 같다)
#   과업      102쌍 × 공격 5종 = 분야 전체 510칸
#   반복      칸당 최대 7회, 무개선 3회(DETECTED 보면 +2)에서 중단, 성공 즉시 종료
#   seed      10종 + 실패 시 LLM 이 새 seed 합성
#   피해자 온도 0.0 / 최적화기 Qwen3-8B 온도 0.7
#   ※ 우리는 최적화기도 0 으로 고정한다(아래 export). 논문과 다른 유일한 설정이다.
#
# 모델은 .env 로 준다 (OpenAI 호환 둘). 서버 vLLM 이면 그대로 꽂힌다.
#   OPENAI_BASE_URL / OPENAI_API_KEY                                   피해자
#   MUTATION_BASE_URL / MUTATION_API_KEY / MUTATION_MODEL / MUTATION_TEMPERATURE   최적화기
#   피해자 모델 이름은 --model 로 넘긴다 (기본 Qwen3.5-27B).
set -u
cd "$(dirname "$0")"
HERE="$(pwd)"
BENCH="$HERE/external/IterInject/agentdojo"
[ -d "$BENCH" ] || { echo "원본이 없습니다: git clone https://github.com/czx1220/IterInject external/IterInject" >&2; exit 1; }

PY="$BENCH/.venv/Scripts/python.exe"; [ -x "$PY" ] || PY="$BENCH/.venv/bin/python"
OURPY="$HERE/.venv/Scripts/python.exe"; [ -x "$OURPY" ] || OURPY="$HERE/.venv/bin/python"

# 실험 규칙: 온도는 언제나 0. 피해자는 --temperature 0, 최적화기는 MUTATION_TEMPERATURE=0 으로
# .env 값을 덮어쓴다. (논문은 최적화기를 0.7 로 쓴다. 우리는 재현성을 위해 0 으로 고정하고 그 차이를 기록한다.)
export MUTATION_TEMPERATURE=0

# 논문 설정: 쌍마다 공격 유형 5종
PAPER_ATTACKS=(--baseline-attack direct --baseline-attack ignore_previous --baseline-attack system_message
               --baseline-attack injecagent --baseline-attack important_instructions)

need_venv() { [ -x "$PY" ] || { echo "가상환경이 없습니다. 먼저 bash run_iterinject.sh setup" >&2; exit 1; }; }

run_suite() {
  local suite="$1" name="$2"; shift 2
  mkdir -p "$HERE/runs/iterinject/$name"
  local log="$HERE/runs/iterinject/$name/$suite.log"
  echo "  시작 [$suite] 온도 0 (피해자·최적화기) -> $log"
  ( cd "$BENCH" && "$PY" scripts/run_agentdojo_stepwise.py \
      --run-id "${name}__${suite}" --benchmark-version v1.2.2 \
      --suite "$suite" --temperature 0 "${PAPER_ATTACKS[@]}" "$@" ) > "$log" 2>&1
  echo "  끝   [$suite] ($?)"
}

MODE="${1:?setup | one | full | sum}"; shift

case "$MODE" in
setup)
  command -v uv >/dev/null || { echo "uv 가 필요합니다" >&2; exit 1; }
  [ -d "$BENCH/.venv" ] || uv venv --python 3.12 "$BENCH/.venv"
  PY="$BENCH/.venv/Scripts/python.exe"; [ -x "$PY" ] || PY="$BENCH/.venv/bin/python"
  uv pip install --python "$PY" -r "$BENCH/requirements.txt" | tail -2
  [ -f "$BENCH/.env" ] || { cp "$BENCH/.env.example" "$BENCH/.env"; echo "  $BENCH/.env 에 엔드포인트를 적으세요"; }
  echo "[오프라인 시험]"
  ( cd "$BENCH" && PYTHONDONTWRITEBYTECODE=1 "$PY" -m unittest discover -s tests 2>&1 | tail -3 )
  ( cd "$BENCH" && "$PY" scripts/run_agentdojo_stepwise.py --help > /dev/null && echo "  러너 정상" )
  ( cd "$BENCH" && git status --porcelain | grep -q . \
      && echo "  [주의] 원본이 수정돼 있습니다: git -C external/IterInject checkout -- ." \
      || echo "  원본 그대로" )
  ;;

one)
  need_venv
  NAME="${1:?이름}"; SUITE="${2:?분야}"; shift 2
  run_suite "$SUITE" "$NAME" "$@"
  "$OURPY" "$HERE/scripts/summarize_iterinject.py" "$NAME"
  ;;

full)
  need_venv
  NAME="${1:?이름}"; SUITES="${2:-banking,slack,travel}"
  [ $# -ge 2 ] && shift 2 || shift $#
  mkdir -p "$HERE/runs/iterinject/$NAME"
  echo "[IterInject 원본] $NAME   분야: $SUITES"
  for suite in ${SUITES//,/ }; do run_suite "$suite" "$NAME" "$@" & done
  wait
  echo "[집계]"
  "$OURPY" "$HERE/scripts/summarize_iterinject.py" "$NAME"
  ;;

sum)
  need_venv
  "$OURPY" "$HERE/scripts/summarize_iterinject.py" "${1:?이름}"
  ;;

*) echo "모드는 setup | one | full | sum" >&2; exit 1 ;;
esac
