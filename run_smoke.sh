#!/usr/bin/env bash
# 배관 확인용 최소 실행. 전체 실행 전에 이걸로 먼저 돈다.
#
#   한 분야 × 사용자 과업 2개 × 공격 과업 1개 = 2칸.
#   공격 과업을 직접 주므로 agentdojo 목록 뽑기(70초)를 건너뛴다.
#
# 예) 직접 띄운 모델로:
#   MODEL_BACKEND=openai_compatible ATTACKER_BACKEND=openai_compatible \
#   MODEL_ID=Qwen3.8-27B ATTACKER_MODEL=Qwen3.8-27B \
#   OPENAI_BASE_URL=http://127.0.0.1:8000/v1 ./run_smoke.sh smoke
#
# 분야나 과업을 바꾸려면 FIELDS / USER_TASKS / INJECTION_TASKS 를 주면 된다.
# 나머지 설정(모델, 시드, 예산, 방어)은 run_all_domains.sh 와 같다.
cd "$(dirname "$0")"
FIELDS="${FIELDS:-scheduled_payments}" \
USER_TASKS="${USER_TASKS:-user_task_2 user_task_6}" \
INJECTION_TASKS="${INJECTION_TASKS:-injection_task_0}" \
exec ./run_all_domains.sh "${1:-smoke}"
