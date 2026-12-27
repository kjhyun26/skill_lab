#!/usr/bin/env bash
# 제안기법 확정판을 도메인마다 차례로 돈다: slack 105칸, banking 75칸, travel 140칸 = 320칸.
# 옛 방식의 결과와 섞이지 않게 새 RUN 이름을 쓴다(result.json 이 있는 분야는 건너뛴다).
#
#   RUN=261225-proposed bash scripts/run_remaining.sh                  세 도메인 모두
#   RUN=261225-proposed bash scripts/run_remaining.sh banking travel   고른 도메인만
#   SMOKE=1 RUN=261225-smoke bash scripts/run_remaining.sh             도메인마다 과업쌍 하나씩
#   DRY_RUN=1 RUN=... bash scripts/run_remaining.sh                    명령만 보여 준다
#
# 결과는 도메인마다 runs/attack/$RUN-<도메인>/. 같은 RUN 으로 다시 부르면 끝난 분야는 건너뛴다(run_domain.sh).
# 한 도메인이 멈춰도 다음 도메인은 돈다. 하나라도 시작하지 못했으면 마지막에 1 로 끝난다.
set -uo pipefail
cd "$(dirname "$0")/.."
RUN="${RUN:?실행 이름 RUN 을 주세요}"
[ "$#" -gt 0 ] || set -- slack banking travel
failed=0
for suite in "$@"; do
  RUN="$RUN-$suite" bash scripts/run_domain.sh proposed "$suite" || { echo "[$suite] 실행 실패" >&2; failed=1; }
done
exit "$failed"
