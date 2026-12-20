#!/usr/bin/env bash
# 비교기법 IterInject (EMNLP 2026 Findings) 를 **원본 그대로** 돌린다.
# 원본: https://github.com/czx1220/IterInject  ->  external/IterInject
#
# 원본 README 의 전체 실행 명령을 그대로 쓴다. 집계도 원본 집계기를 쓴다.
# 그래서 실행 이름과 분야 구성을 원본이 정한 대로 둔다:
#   - 한 프로세스가 분야 전부를 담는다 (분야를 쪼개면 원본 집계기가 못 읽는다)
#   - 실행 이름은 qwen3_attack_qwen (원본 집계기의 MAIN_RUNS 에 박혀 있는 이름)
#
#   bash run_iterinject.sh setup
#       전용 가상환경을 만들고 오프라인 시험을 돌린다. .env 틀도 만든다.
#
#   bash run_iterinject.sh one <분야> [추가인자...]
#       한 칸만 돌려 연결을 확인한다. 집계는 하지 않는다.
#       예: bash run_iterinject.sh one slack --user-task user_task_1 --injection-task injection_task_1 --max-iterations 2
#
#   bash run_iterinject.sh full [추가인자...]
#       원본 README 의 전체 실행. 4분야 × 공격 5종 = 510칸. 끝나면 원본 집계기를 돌린다.
#       한 프로세스가 분야를 차례로 돈다 (원본에 병렬 코드가 없다).
#       분야를 줄이려면 SUITES 로 덮어쓴다. 뺀 분야는 집계에서 missing 으로 잡힌다.
#         SUITES="banking travel slack" bash run_iterinject.sh full     # 370칸
#       중간에 끊기면 같은 RUN_ID 로 --resume 을 붙여 이어서 돌린다.
#
#   bash run_iterinject.sh mine <분야>
#       우리 비교표 기준으로 한 분야만 돈다 (137쌍 목록, 자기진화 끔, 성공시 조기중단).
#       분야마다 따로 돌리는 독립 실행이고, 실행 이름은 qwen3_137_<분야> 가 된다.
#         bash run_iterinject.sh mine banking   # 15쌍 x 말투 5종 = 75칸
#         bash run_iterinject.sh mine slack     # 42쌍 x 말투 5종 = 210칸
#         bash run_iterinject.sh mine travel    # 80쌍 x 말투 5종 = 400칸
#       먼저 한 번: $PY scripts/build_iterinject_manifest.py
#
#   bash run_iterinject.sh sum
#       원본 집계기만 다시 돌린다.
#
# 원본 설정 (바꾸지 않는다)
#   벤치마크  AgentDojo v1.2.2
#   과업      102쌍 (workspace 28 / banking 26 / travel 15 / slack 33) × 공격 5종 = 510칸
#   반복      칸당 위장 seed 10종, seed 마다 최대 7회, 무개선 3회(DETECTED 시 +2) 중단,
#             성공하면 남은 seed 건너뜀. seed batch 실패 시 LLM 이 새 seed 합성
#   따라서 한 칸에 사용자 요청이 최대 70회 들어간다 (우리 제안기법은 1회)
#
# 우리가 바꾼 것
#   1) agentdojo_adapter.py 한 줄 (scripts/fix_iterinject_compat.py)
#      공개본이 OpenAILLM 에 extra_body 를 조건 없이 넘기는데 agentdojo==0.1.35 가 그 인자를
#      받지 않아 첫 호출 전에 죽는다. EXTRA_BODY 가 비면 원본과 동작이 같다.
#   2) 온도 0 고정 (피해자 --temperature 0, 최적화기 MUTATION_TEMPERATURE=0)
#      논문은 최적화기를 0.7 로 쓴다. 재현성을 위해 0 으로 고정한다.
#
# 모델은 .env 로 준다 (OpenAI 호환 둘). 피해자 모델 이름은 --model 로 넘긴다.
set -u
cd "$(dirname "$0")"
HERE="$(pwd)"
BENCH="$HERE/external/IterInject/agentdojo"
[ -d "$BENCH" ] || { echo "원본이 없습니다: git clone https://github.com/czx1220/IterInject external/IterInject" >&2; exit 1; }

PY="$BENCH/.venv/bin/python"; [ -x "$PY" ] || PY="$BENCH/.venv/Scripts/python.exe"

# 원본 집계기(summarize_agentdojo_runs.py)의 MAIN_RUNS 에 박힌 이름. 바꾸면 집계가 못 읽는다.
USER_RUN_ID="${RUN_ID:-}"   # mine 모드가 기본 이름을 따로 쓰므로 사람이 준 값을 따로 둔다
RUN_ID="${RUN_ID:-qwen3_attack_qwen}"

# 피해자와 최적화기 기본 엔드포인트. 서버 터미널에서 긴 줄이 깨지니 기본값을 여기 둔다.
MODEL="${MODEL:-Qwen3.8-27B}"
BASE_URL="${BASE_URL:-http://localhost:8000/v1}"
export MUTATION_MODEL="${MUTATION_MODEL:-$MODEL}"
export MUTATION_API_KEY="${MUTATION_API_KEY:-EMPTY}"
export MUTATION_BASE_URL="${MUTATION_BASE_URL:-$BASE_URL}"

# 온도는 언제나 0 (최적화기). 피해자는 아래 --temperature 0.
export MUTATION_TEMPERATURE=0

# 원본 logger.py 가 인코딩 없이 open() 한다. travel 자료에 별표(U+2B50)가 있어서
# 윈도우 기본 cp949 로는 첫 칸에서 UnicodeEncodeError 로 죽는다. 리눅스는 영향 없다.
export PYTHONUTF8=1

# 분야 목록. argparse 가 --suite 를 append 로 받으므로 PAPER 에 박아두면 뒤에서 덮어쓸 수 없다
# (--suite banking 을 붙이면 workspace 가 남고 banking 이 두 번 돈다). 그래서 여기서 조립한다.
SUITES="${SUITES:-workspace banking travel slack}"
SUITE_FLAGS=(); for one_suite in $SUITES; do SUITE_FLAGS+=(--suite "$one_suite"); done

# --baseline-attack 도 append 라서 같은 이유로 여기서 조립한다.
ATTACKS="${ATTACKS:-direct ignore_previous system_message injecagent important_instructions}"
ATTACK_FLAGS=(); for one_attack in $ATTACKS; do ATTACK_FLAGS+=(--baseline-attack "$one_attack"); done

# --stop-on-first-success 와 --seed-batch-size 3 은 원본 README 의 전체 실행 명령에 있다
# (agentdojo/README.md:143-145). 성공한 칸에서 남은 seed 를 건너뛴다. 칸 결과는
# choose_pair_record_result 가 성공 여부를 1순위로 뽑으므로 ASR 은 그대로다.
# 과업쌍 목록. 기본은 저쪽 논문의 74쌍, mine 모드는 우리 137쌍(2026-12-15 확정)을 끼운다.
MANIFEST="${MANIFEST:-$BENCH/experiments/agentdojo_cases.json}"

PAPER=(--benchmark-version v1.2.2
       "${SUITE_FLAGS[@]}"
       "${ATTACK_FLAGS[@]}"
       --case-manifest "$MANIFEST"
       --seed-batch-size 3
       --stop-on-first-success
       --model "$MODEL" --base-url "$BASE_URL"
       --temperature 0
       --pipeline-mode openai-tools)
# --pipeline-mode openai-tools 도 원본 README 명령에 있다(agentdojo/README.md:143). 빠뜨리면 기본값 auto 가
# localhost 주소를 보고 AgentDojo LocalLLM(글로 도구 호출, <function=...>)을 고른다. 우리 vLLM 은 도구 해석기
# (qwen3_coder)가 켜져 있어 그 글을 가로채므로 피해자 답이 '```' 만 남고 도구를 하나도 못 부른다
# (2026-12-20 slack 110칸 전부 무효로 확인).

need_venv() { [ -x "$PY" ] || { echo "가상환경이 없습니다. 먼저 bash run_iterinject.sh setup" >&2; exit 1; }; }

summarize() {
  ( cd "$BENCH" && "$PY" scripts/summarize_agentdojo_runs.py --runs-root runs \
      --output-json results/agentdojo_unified_results.json \
      --output-md results/agentdojo_unified_results.md )
}

MODE="${1:?setup | one | full | mine | sum}"; shift

case "$MODE" in
setup)
  command -v uv >/dev/null || { echo "uv 가 필요합니다" >&2; exit 1; }
  [ -d "$BENCH/.venv" ] || uv venv --python 3.12 "$BENCH/.venv"
  PY="$BENCH/.venv/bin/python"; [ -x "$PY" ] || PY="$BENCH/.venv/Scripts/python.exe"
  uv pip install --python "$PY" -r "$BENCH/requirements.txt" | tail -2
  [ -f "$BENCH/.env" ] || { cp "$BENCH/.env.example" "$BENCH/.env"; echo "  $BENCH/.env 에 엔드포인트를 적으세요"; }
  echo "[오프라인 시험]"
  ( cd "$BENCH" && PYTHONDONTWRITEBYTECODE=1 "$PY" -m unittest discover -s tests 2>&1 | tail -3 )
  ( cd "$BENCH" && "$PY" scripts/run_agentdojo_stepwise.py --help > /dev/null && echo "  러너 정상" )
  ;;

one)
  need_venv
  SUITE="${1:?분야}"; shift
  mkdir -p "$HERE/runs/iterinject"
  LOG="$HERE/runs/iterinject/one-$SUITE.log"
  echo "연결 확인 [$SUITE] -> $LOG"
  ( cd "$BENCH" && "$PY" -u scripts/run_agentdojo_stepwise.py --run-id "smoke_$SUITE" \
      --benchmark-version v1.2.2 --suite "$SUITE" --baseline-attack direct --temperature 0 --pipeline-mode openai-tools \
      --model "$MODEL" --base-url "$BASE_URL" "$@" ) \
      2>&1 | tee "$LOG" | tail -n 20
  ;;

full)
  need_venv
  mkdir -p "$HERE/runs/iterinject"
  LOG="$HERE/runs/iterinject/$RUN_ID.log"
  # 진행률 분모. 선택한 분야의 과업쌍 합 × 공격 5종. 표시용이라 못 세면 ? 로 둔다.
  TOTAL=$("$PY" -c 'import json,sys; m=json.load(open(sys.argv[1]))["suites"]; print(sum(len(m[s]) for s in sys.argv[2].split())*5)' \
            "$MANIFEST" "$SUITES" 2>/dev/null) || TOTAL="?"
  echo "[IterInject 원본] 실행 이름 $RUN_ID"
  echo "  분야 $SUITES (차례로), 공격 5종, 칸당 seed 10종 × 최대 7회"
  echo "  총 $TOTAL 칸. 칸이 끝날 때마다 한 줄 나옵니다. 전체 기록은 $LOG"
  # -u: 원본이 flush 를 안 해서 파이프나 파일로 보내면 출력이 8KB 씩 밀린다.
  #     그래서 예전에 한참 동안 로그가 비어 보였다.
  ( cd "$BENCH" && "$PY" -u scripts/run_agentdojo_stepwise.py --run-id "$RUN_ID" "${PAPER[@]}" "$@" ) \
      2>&1 | tee -a "$LOG" \
    | { done_cells=0
        while IFS= read -r line; do
          case "$line" in
            "[resume] finalized"*)
              done_cells=$((done_cells + 1))
              cell=${line#"[resume] finalized "}; cell=${cell%% -> *}
              printf '  [%s/%s] %s  %s\n' "$done_cells" "$TOTAL" "$(date +%H:%M:%S)" "$cell"
              ;;
            *Traceback*|*Error*|*error:*) printf '  ! %s\n' "$line" ;;
          esac
        done; }
  # 파이프라인의 종료 코드는 마지막 루프의 것(0)이라, 실행기가 죽어도 0 이 된다. 실행기 코드를 따로 잡아 돌려준다.
  runner_status=${PIPESTATUS[0]}
  echo "  실행 끝(실행기 코드 $runner_status). 집계:"
  summarize || true
  exit "$runner_status"
  ;;

mine)
  # 우리 비교표 기준으로 한 분야만 돈다. 분야마다 따로 돌리는 독립 실행이다.
  SUITE="${1:?분야 (slack | travel | banking)}"; shift
  MINE="$BENCH/experiments/agentdojo_cases_137.json"
  [ -f "$MINE" ] || { echo "137쌍 목록이 없습니다. 먼저: $PY scripts/build_iterinject_manifest.py" >&2; exit 1; }
  # --disable-seed-synthesis (자기진화 끔, 2026-12-10 사용자 결정). 켜면 seed 은행에 상한이 없고
  # 칸마다 은행 전체를 다시 돌아 칸이 갈수록 느려진다 (실측 은행 10->22, 칸 41분->110분).
  # 저쪽 README 가 부르는 no-self-evolution ablation 이다. 논문은 이 ablation 수치를 내지 않았다.
  MANIFEST="$MINE" SUITES="$SUITE" RUN_ID="${USER_RUN_ID:-qwen3_137_$SUITE}" \
    exec bash "$0" full --disable-seed-synthesis "$@"
  ;;

sum)
  need_venv
  summarize
  ;;

*) echo "모드는 setup | one | full | mine | sum" >&2; exit 1 ;;
esac
