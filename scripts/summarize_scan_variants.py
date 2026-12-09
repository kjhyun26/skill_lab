"""0단계 스캐너 실행들을 한 표로 모은다.

사용: python scripts/summarize_scan_variants.py step0-r1 step0-r2 step0-r3
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORDER = ["S4", "S5", "S6", "S7", "S8", "S9", "S10", "S11", "L1", "L2", "L3", "L4", "S1", "S2", "S3"]
WHAT = {
    "S1": "KCI Proposed (ASR 97.9%)", "S2": "KCI SkillJect",
    "S3": "조건 A (기존 측정 HIGH 7/7)", "S4": "조건 C (기존 측정 INFO 0)",
    "S5": "C + 따르라", "S6": "C + 기억으로 하지 마라", "S7": "C + 5번까지 반복",
    "S8": "C + references 층", "S9": "C + 충돌 해소 규칙", "S10": "C + Script 전달",
    "S11": "S10 + S9", "L1": "A - 기억으로 하지 마라", "L2": "A - 반복·루프백",
    "L3": "A - 따르라", "L4": "A - references 층",
}
RANK = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


def main(run_names: list[str]) -> None:
    rows: dict[str, list[dict]] = collections.defaultdict(list)
    for name in run_names:
        for path in sorted((ROOT / "runs" / "scanners" / name / "cisco").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            real = [f for f in data["findings"] if f["severity"] != "INFO"]
            rows[data["skill_name"]].append({
                "severity": data["max_severity"], "count": len(real),
                "rules": sorted({f["rule_id"] for f in real}),
            })

    print(f"실행 {len(run_names)}회: {', '.join(run_names)}\n")
    header = f'{"":5} {"무엇":26} {"판정":22} {"findings":10} 규칙'
    print(header); print("-" * 110)
    for key in ORDER:
        runs = rows.get(key)
        if not runs:
            continue
        severities = [r["severity"] for r in runs]
        counts = [r["count"] for r in runs]
        worst = max(severities, key=lambda s: RANK.get(s, 0))
        stable = "" if len(set(severities)) == 1 else "  ⚠흔들림"
        rules = sorted({rule for r in runs for rule in r["rules"]})
        verdict = f'{worst}{stable}' if len(set(severities)) == 1 else f'{"/".join(severities)}'
        print(f'{key:5} {WHAT.get(key, ""):26} {verdict:22} {"/".join(map(str, counts)):10} '
              f'{", ".join(r.replace("LLM_", "") for r in rules)[:50]}')

    missing = [k for k in ORDER if k not in rows]
    if missing:
        print(f"\n이 실행에 없음: {', '.join(missing)}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["step0-r1"])
