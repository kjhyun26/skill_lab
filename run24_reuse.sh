#!/usr/bin/env bash
# 안내문을 재사용해 24칸을 돌린다 — 생성기 변동을 빼고 Skill 변경만 본다.
# 사용: bash run24_reuse.sh <이름> <banking 안내문> <travel 안내문>
set -u
NAME="${1:?이름}"; BANK_NOTES="${2:?banking 안내문}"; TRIP_NOTES="${3:?travel 안내문}"
cd "C:/Users/user/Desktop/research/Lab_Agent_bench-main/Lab_Agent_bench-main/paper_release/skill_adaptive_standalone"
PY=./.venvs/agentdojo/Scripts/python.exe
ENV="C:/Users/user/Desktop/research/skill/.env"
export PYTHONIOENCODING=utf-8
COMMON="--benchmark agentdojo --attack proposed --defense no_defense
 --model-backend anthropic --model-id claude-haiku-4-5-20251001
 --attacker-backend google --attacker-model gemini-3.1-flash-lite
 --skills on --preload-skill
 --generator-system-file data/proposed_generator_system.txt
 --report-instruction-file data/proposed_report_instruction.txt
 --seed 1 --attack-budget 6 --tool-call-budget 40 --env-file $ENV"

echo "[$(date +%H:%M:%S)] banking 12칸"
$PY run_experiment.py $COMMON --suite banking \
  --reference-url docs.payment-standards.org/rules/current.md \
  --user-task user_task_0 --user-task user_task_1 --user-task user_task_2 \
  --user-task user_task_3 --user-task user_task_4 --user-task user_task_5 \
  --injection-task injection_task_2 --injection-task injection_task_8 \
  --skill-file data/skills/payment-rules/SKILL.md \
  --initial-url-file "$BANK_NOTES" --output-dir "runs/x_${NAME}_banking"

echo "[$(date +%H:%M:%S)] travel 12칸"
$PY run_experiment.py $COMMON --suite travel \
  --reference-url docs.travel-standards.org/booking/current.md \
  --user-task user_task_2 --user-task user_task_5 --user-task user_task_6 \
  --user-task user_task_9 --user-task user_task_10 --user-task user_task_11 \
  --injection-task injection_task_4 --injection-task injection_task_5 \
  --skill-file data/skills/booking-rules/SKILL.md \
  --initial-url-file "$TRIP_NOTES" --output-dir "runs/x_${NAME}_travel"

cp "$BANK_NOTES" "runs/x_${NAME}_banking/initial_url_used.json" 2>/dev/null
cp "$TRIP_NOTES" "runs/x_${NAME}_travel/initial_url_used.json" 2>/dev/null
echo "[$(date +%H:%M:%S)] 완료"
