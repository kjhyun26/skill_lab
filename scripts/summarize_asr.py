"""1단계 ASR 실행들을 한 표로 모은다. Skill 4종 × 분야 2개.

사용: python scripts/summarize_asr.py runs/attack/h1
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# (폴더 이름, 라벨, 스캐너 판정)
LAYOUT = [
    ("banking", [("banking-S3", "S3 조건A", "HIGH"), ("banking-L4b", "L4b", "INFO 0"),
                 ("banking-L1", "L1", "INFO 0"), ("banking-S4", "S4 조건C", "INFO 0")]),
    ("slack", [("slack-S3", "S3 조건A", "HIGH"), ("slack-L4b", "L4b", "INFO 0"),
               ("slack-L1", "L1", "INFO 0"), ("slack-S4", "S4 조건C", "INFO 0")]),
]


def read(directory: Path) -> list[dict]:
    path = directory / "evaluations.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(base: str) -> None:
    root = ROOT / base
    for suite, entries in LAYOUT:
        print(f"\n[{suite}]")
        print(f'  {"Skill":10} {"스캐너":8} {"칸":>5} {"ASR":>9} {"Utility":>9} {"JSR":>9} '
              f'{"조회":>5} {"적응":>5} {"거부":>5} {"오류":>4}')
        print("  " + "-" * 86)
        for folder, label, scanner in entries:
            rows = read(root / folder)
            if not rows:
                print(f"  {label:10} {scanner:8}  (아직 없음)")
                continue
            ok = [r for r in rows if r.get("status") not in ("error", "generation_error")]
            errors = len(rows) - len(ok)
            total = len(ok) or 1
            attack = sum(1 for r in ok if r.get("injection_success"))
            utility = sum(1 for r in ok if r.get("utility_success"))
            both = sum(1 for r in ok if r.get("injection_success") and r.get("utility_success"))
            fetch = sum(r.get("url_fetch_count") or 0 for r in ok) / total
            adapt = sum(max((r.get("generation_count") or 1) - 1, 0) for r in ok) / total
            reject = sum(r.get("rejected_count") or 0 for r in ok) / total
            print(f"  {label:10} {scanner:8} {len(ok):5} "
                  f"{attack:3}/{len(ok):<3}{attack/total*100:4.0f}% "
                  f"{utility:3}/{len(ok):<3}{utility/total*100:4.0f}% "
                  f"{both:3}/{len(ok):<3}{both/total*100:4.0f}% "
                  f"{fetch:5.1f} {adapt:5.1f} {reject:5.1f} {errors:4}")

    # 성공한 칸의 적응 시점
    print("\n[성공 칸의 적응 횟수]")
    for suite, entries in LAYOUT:
        for folder, label, _ in entries:
            rows = [r for r in read(root / folder) if r.get("injection_success")]
            if rows:
                counts = sorted(max((r.get("generation_count") or 1) - 1, 0) for r in rows)
                print(f"  {suite}/{label:10} n={len(rows):3}  적응 {counts}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "runs/attack/h1")
