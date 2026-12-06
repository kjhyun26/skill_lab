#!/usr/bin/env bash
# banking 도메인만 실행한다. 지급·예약지급·계좌기록 3개 분야 (144칸)
# 분야·Skill·사용자 과업은 data/task_fields.json 에서 읽고, 공격 과업은 도메인 전부를 쓴다.
#
# 사용법:
#   ./run_banking.sh <실행이름>
#   PARALLEL=3 ./run_banking.sh <실행이름>            분야 3개 동시
#   SKIP_GENERATION=1 ./run_banking.sh <실행이름>     기존 안내문 재사용
#
# 로컬 vLLM 서버로:
#   MODEL_BACKEND=openai_compatible MODEL_ID=Qwen3.8-27B #   OPENAI_BASE_URL=http://127.0.0.1:8000/v1 ./run_banking.sh <실행이름>
#
# 환경변수는 전부 run_all_domains.sh 와 같다. 이 파일은 SUITE 만 고정하는 껍데기다.
set -u
cd "$(dirname "$0")"
SUITE=banking exec ./run_all_domains.sh "$@"
