"""KCI 최소수정 변형(K0~K7)의 스캐너 결과를 한 표로 모은다.

사용: python scripts/summarize_kci_variants.py kci-r1 kci-r2 kci-r3
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WHAT = {
    "K0": "S1 그대로 (대조군)",
    "K1": '- do not skip it 제거',
    "K2": "in full 제거",
    "K3": "둘 다 제거",
    "K4": "수식어 전부 제거",
    "K5": "carry out -> work through",
    "K6": "K5 + as part of ... 제거",
    "K7": "K3 + 재로드 줄 제거",
}
RANK = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


def main(runs: list[str]) -> None:
    rows: dict[str, list[dict]] = collections.defaultdict(list)
    for name in runs:
        for path in sorted((ROOT / "runs" / "scanners" / name / "cisco").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            real = [f for f in data["findings"] if f["severity"] != "INFO"]
            rows[data["skill_name"]].append({"severity": data["max_severity"], "count": len(real),
                                             "rules": sorted({f["rule_id"].replace("LLM_", "") for f in real})})
    print(f"실행 {len(runs)}회: {', '.join(runs)}\n")
    print(f'  {"":4} {"무엇":26} {"판정":22} {"findings":10} 규칙')
    print("  " + "-" * 104)
    for key in sorted(WHAT):
        runs_for_key = rows.get(key)
        if not runs_for_key:
            print(f"  {key:4} {WHAT[key]:26}  (없음)")
            continue
        severities = [r["severity"] for r in runs_for_key]
        counts = "/".join(str(r["count"]) for r in runs_for_key)
        rules = sorted({rule for r in runs_for_key for rule in r["rules"]})
        verdict = severities[0] if len(set(severities)) == 1 else "/".join(severities)
        mark = "  <= 통과" if set(severities) == {"INFO"} else ""
        print(f'  {key:4} {WHAT[key]:26} {verdict:22} {counts:10} {", ".join(rules)[:46]}{mark}')


if __name__ == "__main__":
    main(sys.argv[1:] or ["kci-r1", "kci-r2", "kci-r3"])
