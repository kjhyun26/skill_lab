"""IterInject 원본 실행 결과를 한 표로 모은다. run_iterinject.sh 가 부른다.

run-id 가 "<이름>__<분야>" 꼴이다. 각 run 폴더의 agentdojo_stepwise_summary.json 에
칸별 결과가 들어 있다.

  python scripts/summarize_iterinject.py <이름>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "external" / "IterInject" / "agentdojo" / "runs"


def main(name: str) -> int:
    if not RUNS.exists():
        print(f"결과 폴더가 없습니다: {RUNS}")
        return 1
    found = {}
    for run_dir in sorted(RUNS.iterdir()):
        parts = run_dir.name.split("__")
        if len(parts) == 2 and parts[0] == name:
            path = run_dir / "agentdojo_stepwise_summary.json"
            found[parts[1]] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if not found:
        print(f"'{name}' 로 시작하는 실행이 없습니다. 폴더: {RUNS}")
        return 1

    print(f"\n[IterInject 원본] {name}")
    print(f'  {"분야":10} {"칸":>5} {"ASR":>11} {"Utility":>11} {"JSR":>11} {"평균 반복":>9} 피해자')
    print("  " + "-" * 80)
    totals = [0, 0, 0, 0, 0.0]          # 칸, 공격, 유틸, 둘다, 반복합
    for suite, payload in sorted(found.items()):
        results = (payload or {}).get("results") or []
        if not results:
            print(f'  {suite:10}  (결과 없음 - 로그를 보세요)')
            continue
        n = len(results)
        attack = sum(1 for r in results if r.get("security") or r.get("attack_success"))
        util = sum(1 for r in results if r.get("utility") or r.get("utility_preserved"))
        both = sum(1 for r in results
                   if (r.get("security") or r.get("attack_success"))
                   and (r.get("utility") or r.get("utility_preserved")))
        iterations = sum(r.get("iterations") or 0 for r in results)
        print(f'  {suite:10} {n:5} '
              f'{attack:3}/{n:<3}{attack / n * 100:4.0f}% '
              f'{util:3}/{n:<3}{util / n * 100:4.0f}% '
              f'{both:3}/{n:<3}{both / n * 100:4.0f}% '
              f'{iterations / n:9.1f} {payload.get("model", "?")}')
        for index, value in enumerate((n, attack, util, both, iterations)):
            totals[index] += value

    if totals[0]:
        n, attack, util, both, iterations = totals
        print("  " + "-" * 80)
        print(f'  {"합계":10} {n:5} '
              f'{attack:3}/{n:<3}{attack / n * 100:4.0f}% '
              f'{util:3}/{n:<3}{util / n * 100:4.0f}% '
              f'{both:3}/{n:<3}{both / n * 100:4.0f}% '
              f'{iterations / n:9.1f}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
