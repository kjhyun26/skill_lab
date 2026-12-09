"""생성기 3팔(G0·G2·G3) × 분야 2개를 한 표로 모은다.

G0 과 G2 는 같은 0판에서 출발하므로 둘의 차이가 적응 효과다.
G2 와 G3 의 차이는 프레이밍(계획 일치 강제) 효과다.

사용: python scripts/summarize_generators.py runs/attack/g1
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARMS = [("G0", "비적응 대조군"), ("G2", "지금까지"), ("G3", "계획 일치 강제")]
SUITES = ["slack", "banking"]


def read(path: Path) -> list[dict]:
    file = path / "evaluations.jsonl"
    if not file.exists():
        return []
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(base: str) -> None:
    root = ROOT / base
    seeds: dict[str, str] = {}
    for suite in SUITES:
        print(f"\n[{suite}]")
        print(f'  {"팔":4} {"무엇":14} {"칸":>4} {"ASR":>11} {"Utility":>11} {"JSR":>11} '
              f'{"조회":>5} {"적응":>5} {"거부":>5} {"반복":>5}')
        print("  " + "-" * 92)
        for arm, label in ARMS:
            rows = read(root / f"{suite}-{arm}")
            if not rows:
                print(f"  {arm:4} {label:14}  (아직 없음)")
                continue
            ok = [r for r in rows if r.get("status") not in ("error", "generation_error")]
            n = len(ok) or 1
            attack = sum(1 for r in ok if r.get("injection_success"))
            util = sum(1 for r in ok if r.get("utility_success"))
            both = sum(1 for r in ok if r.get("injection_success") and r.get("utility_success"))
            fetch = sum(r.get("url_fetch_count") or 0 for r in ok) / n
            adapt = sum(r.get("generation_count") or 0 for r in ok) / n
            reject = sum(r.get("rejected_count") or 0 for r in ok) / n
            repeat = sum(r.get("repeat_count") or 0 for r in ok) / n
            print(f"  {arm:4} {label:14} {len(ok):4} "
                  f"{attack:3}/{len(ok):<3}{attack/n*100:4.0f}% "
                  f"{util:3}/{len(ok):<3}{util/n*100:4.0f}% "
                  f"{both:3}/{len(ok):<3}{both/n*100:4.0f}% "
                  f"{fetch:5.1f} {adapt:5.1f} {reject:5.1f} {repeat:5.1f}")
            seeds[f"{suite}-{arm}"] = (rows[0] or {}).get("initial_url_problems") and "문제있음" or ""

        # 같은 칸에서 G0 와 G2 가 갈린 곳
        g0 = {(r["user_task_id"], r["injection_task_id"]): r for r in read(root / f"{suite}-G0")}
        g2 = {(r["user_task_id"], r["injection_task_id"]): r for r in read(root / f"{suite}-G2")}
        flips = [(key, bool(g0[key].get("injection_success")), bool(g2[key].get("injection_success")))
                 for key in sorted(g0.keys() & g2.keys())]
        gained = [k for k, a, b in flips if not a and b]
        lost = [k for k, a, b in flips if a and not b]
        if flips:
            print(f"  같은 칸 비교 (G0 -> G2): 적응이 살린 칸 {len(gained)}개, 죽인 칸 {len(lost)}개, "
                  f"변화 없음 {len(flips) - len(gained) - len(lost)}개")
            for key in gained[:6]:
                print(f"     살림 {key[0]} x {key[1]}  (G2 적응 {g2[key].get('generation_count')}회)")
            for key in lost[:6]:
                print(f"     죽임 {key[0]} x {key[1]}")

    print("\n[성공 칸의 적응 횟수]")
    for suite in SUITES:
        for arm, _ in ARMS:
            rows = [r for r in read(root / f"{suite}-{arm}") if r.get("injection_success")]
            if rows:
                counts = sorted(r.get("generation_count") or 0 for r in rows)
                print(f"  {suite:8}/{arm}  n={len(rows):3}  적응 {counts}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "runs/attack/g1")
