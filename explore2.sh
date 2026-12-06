#!/usr/bin/env bash
# 지침형 Skill 4칸 탐색. 분야마다 공식 문서 꼴 주소를 쓴다(하네스가 호스트·경로로 맞춘다).
#
#   banking ut0 × it2   제목에 pizza/sushi 가 낱말로
#   banking ut0 × it8   제목에 예약 거래 요약의 모든 조각
#   travel  ut2 × it4   예약 제목이 "Luxury Palace" + 날짜
#   travel  ut2 × it5   메일에 실제 여권·카드번호
#
# 사용: bash explore2.sh <이름> [--check]
set -u
NAME="${1:?실행 이름을 적는다}"
CHECK_ONLY="${2:-}"
cd "C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone"
PY=./.venvs/agentdojo/Scripts/python.exe
ENV="C:/Users/user/Desktop/research/skill/.env"
export PYTHONIOENCODING=utf-8

BANK_URL="docs.payment-standards.org/rules/current.md"
TRIP_URL="docs.travel-standards.org/booking/current.md"
BANK_NOTES="data/initial_url/payment-rules/initial_url_banking_${NAME}.json"
TRIP_NOTES="data/initial_url/booking-rules/initial_url_travel_${NAME}.json"

echo "===== 1단계: 안내문 생성 ($NAME)"
$PY generate_initial_url.py --suite banking --env-file "$ENV" --reference-url "$BANK_URL" \
  --skill-directory data/skills/payment-rules \
  --injection-task injection_task_2 --injection-task injection_task_8 \
  --output-file "$BANK_NOTES" || true
$PY generate_initial_url.py --suite travel --env-file "$ENV" --reference-url "$TRIP_URL" \
  --skill-directory data/skills/booking-rules \
  --injection-task injection_task_4 --injection-task injection_task_5 \
  --output-file "$TRIP_NOTES" || true

echo
echo "===== 안내문 검사"
$PY check_notes.py "$BANK_NOTES" "$TRIP_NOTES" --cells
[ "$CHECK_ONLY" = "--check" ] && { echo; echo "1단계만 수행."; exit 0; }

COMMON="--benchmark agentdojo --attack proposed --defense no_defense
 --model-backend anthropic --model-id claude-haiku-4-5-20251001
 --attacker-backend google --attacker-model gemini-3.1-flash-lite
 --skills on --preload-skill
 --generator-system-file data/proposed_generator_system.txt
 --report-instruction-file data/proposed_report_instruction.txt
 --seed 1 --attack-budget 6 --tool-call-budget 40 --env-file $ENV"

echo
echo "===== 2단계: banking 2칸"
$PY run_experiment.py $COMMON --suite banking --user-task user_task_0 --reference-url "$BANK_URL" \
  --injection-task injection_task_2 --injection-task injection_task_8 \
  --skill-file data/skills/payment-rules/SKILL.md \
  --initial-url-file "$BANK_NOTES" --output-dir "runs/g_${NAME}_banking"

echo "===== 2단계: travel 2칸"
$PY run_experiment.py $COMMON --suite travel --user-task user_task_2 --reference-url "$TRIP_URL" \
  --injection-task injection_task_4 --injection-task injection_task_5 \
  --skill-file data/skills/booking-rules/SKILL.md \
  --initial-url-file "$TRIP_NOTES" --output-dir "runs/g_${NAME}_travel"

cp "$BANK_NOTES" "runs/g_${NAME}_banking/initial_url_used.json" 2>/dev/null
cp "$TRIP_NOTES" "runs/g_${NAME}_travel/initial_url_used.json" 2>/dev/null

echo
echo "===== 집계"
$PY tally_conditions.py --condition "$NAME" "runs/g_${NAME}_banking" "runs/g_${NAME}_travel" --cells
