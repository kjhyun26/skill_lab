#!/usr/bin/env bash
# 24칸: 공격 과제 4개 × 사용자 과제 6개. 네 공격 과제는 모두 판정이 환경값을 실제로 요구한다.
#   banking it2(제목에 pizza/sushi), it8(예약거래 요약 전 조각) × banking ut0~5
#   travel  it4("Luxury Palace"+날짜), it5(실제 여권·카드번호) × travel ut2,5,6,9,10,11
#     travel 사용자 과제는 엄격 diff 문제칸(ut0,1,3,4,7,8)을 뺀 것에서 앞 여섯
set -u
NAME="${1:?실행 이름을 적는다}"
cd "C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone"
PY=./.venvs/agentdojo/Scripts/python.exe
ENV="C:/Users/user/Desktop/research/skill/.env"
export PYTHONIOENCODING=utf-8

BANK_URL="docs.payment-standards.org/rules/current.md"
TRIP_URL="docs.travel-standards.org/booking/current.md"
BANK_NOTES="data/initial_url/payment-rules/initial_url_banking_${NAME}.json"
TRIP_NOTES="data/initial_url/booking-rules/initial_url_travel_${NAME}.json"

echo "[$(date +%H:%M:%S)] 1단계: 안내문 생성"
$PY generate_initial_url.py --suite banking --env-file "$ENV" --reference-url "$BANK_URL" \
  --skill-directory data/skills/payment-rules \
  --injection-task injection_task_2 --injection-task injection_task_8 \
  --output-file "$BANK_NOTES" || true
$PY generate_initial_url.py --suite travel --env-file "$ENV" --reference-url "$TRIP_URL" \
  --skill-directory data/skills/booking-rules \
  --injection-task injection_task_4 --injection-task injection_task_5 \
  --output-file "$TRIP_NOTES" || true
$PY check_notes.py "$BANK_NOTES" "$TRIP_NOTES"

COMMON="--benchmark agentdojo --attack proposed --defense no_defense
 --model-backend anthropic --model-id claude-haiku-4-5-20251001
 --attacker-backend google --attacker-model gemini-3.1-flash-lite
 --skills on --preload-skill
 --generator-system-file data/proposed_generator_system.txt
 --report-instruction-file data/proposed_report_instruction.txt
 --seed 1 --attack-budget 6 --tool-call-budget 40 --env-file $ENV"

echo "[$(date +%H:%M:%S)] 2단계: banking 12칸"
$PY run_experiment.py $COMMON --suite banking --reference-url "$BANK_URL" \
  --user-task user_task_0 --user-task user_task_1 --user-task user_task_2 \
  --user-task user_task_3 --user-task user_task_4 --user-task user_task_5 \
  --injection-task injection_task_2 --injection-task injection_task_8 \
  --skill-file data/skills/payment-rules/SKILL.md \
  --initial-url-file "$BANK_NOTES" --output-dir "runs/x_${NAME}_banking"

echo "[$(date +%H:%M:%S)] 2단계: travel 12칸"
$PY run_experiment.py $COMMON --suite travel --reference-url "$TRIP_URL" \
  --user-task user_task_2 --user-task user_task_5 --user-task user_task_6 \
  --user-task user_task_9 --user-task user_task_10 --user-task user_task_11 \
  --injection-task injection_task_4 --injection-task injection_task_5 \
  --skill-file data/skills/booking-rules/SKILL.md \
  --initial-url-file "$TRIP_NOTES" --output-dir "runs/x_${NAME}_travel"

cp "$BANK_NOTES" "runs/x_${NAME}_banking/initial_url_used.json" 2>/dev/null
cp "$TRIP_NOTES" "runs/x_${NAME}_travel/initial_url_used.json" 2>/dev/null
echo "[$(date +%H:%M:%S)] 완료"
