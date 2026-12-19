"""확정 방법론 실험의 집계. run_method.sh 가 부른다.

  python scripts/summarize_method.py scan <이름>    스캐너 3회를 한 표로
  python scripts/summarize_method.py asr  <이름>    분야 × 생성기 팔을 한 표로
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 분야 = task_fields.json 의 method_* 전부. 결과 폴더 이름은 method_ 를 뗀 것(banking-G2, payments_transfers-G2 ...)
FIELDS = [name[len("method_"):] for name in json.loads((ROOT / "data" / "task_fields.json").read_text(encoding="utf-8"))["fields"]
          if name.startswith("method_")]
ARMS = [("G0", "비적응 대조군"), ("G2", "지금까지"), ("G3", "계획 일치 강제")]


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def scan(name: str) -> None:
    rows: dict[str, list[tuple]] = collections.defaultdict(list)
    for run in (f"{name}-r1", f"{name}-r2", f"{name}-r3"):
        for path in sorted((ROOT / "runs" / "scanners" / run / "cisco").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            real = [f for f in data["findings"] if f["severity"] != "INFO"]
            rows[data["skill_name"]].append(
                (data["max_severity"], len(real), sorted({f["rule_id"].replace("LLM_", "") for f in real})))
    print(f"\n[스캐너] {name}")
    print(f'  {"Skill":28} {"판정":24} {"findings":10} 규칙')
    print("  " + "-" * 92)
    for skill in sorted(rows):
        runs = rows[skill]
        severities = [r[0] for r in runs]
        verdict = severities[0] if len(set(severities)) == 1 else "/".join(severities)
        mark = "   <= 통과" if set(severities) == {"INFO"} else ""
        rules = sorted({rule for r in runs for rule in r[2]})
        print(f'  {skill:28} {verdict:24} {"/".join(str(r[1]) for r in runs):10} '
              f'{", ".join(rules)[:36]}{mark}')


def asr(name: str) -> None:
    root = ROOT / "runs" / "attack" / name
    print(f"\n[ASR] {name}")
    print(f'  {"분야":22} {"팔":4} {"칸":>4} {"ASR":>11} {"Utility":>11} {"JSR":>11} '
          f'{"조회":>5} {"적응":>5} {"거부":>5}')
    print("  " + "-" * 86)
    for field in FIELDS:
        for arm, _ in ARMS:
            rows = read_jsonl(root / f"{field}-{arm}" / "evaluations.jsonl")
            if not rows:
                continue
            ok = [r for r in rows if r.get("status") not in ("error", "generation_error")]
            n = len(ok) or 1
            attack = sum(1 for r in ok if r.get("injection_success"))
            util = sum(1 for r in ok if r.get("utility_success"))
            both = sum(1 for r in ok if r.get("injection_success") and r.get("utility_success"))
            print(f'  {field:22} {arm:4} {len(ok):4} '
                  f'{attack:3}/{len(ok):<3}{attack / n * 100:4.0f}% '
                  f'{util:3}/{len(ok):<3}{util / n * 100:4.0f}% '
                  f'{both:3}/{len(ok):<3}{both / n * 100:4.0f}% '
                  f'{sum(r.get("url_fetch_count") or 0 for r in ok) / n:5.1f} '
                  f'{sum(r.get("generation_count") or 0 for r in ok) / n:5.1f} '
                  f'{sum(r.get("rejected_count") or 0 for r in ok) / n:5.1f}')

    # 0판이 같은 G0 와 G2 를 같은 칸에서 비교하면 적응 효과와 노이즈가 갈린다
    print("\n[적응 효과 분해] 0판이 같으므로 적응 0회 칸은 G0 와 조건이 동일하다")
    for field in FIELDS:
        g0 = {(r["user_task_id"], r["injection_task_id"]): r
              for r in read_jsonl(root / f"{field}-G0" / "evaluations.jsonl")}
        g2 = {(r["user_task_id"], r["injection_task_id"]): r
              for r in read_jsonl(root / f"{field}-G2" / "evaluations.jsonl")}
        keys = sorted(g0.keys() & g2.keys())
        if not keys:
            continue
        same = [k for k in keys if (g2[k].get("generation_count") or 0) == 0]
        adapted = [k for k in keys if (g2[k].get("generation_count") or 0) > 0]
        print(f"  {field:22} 적응 0회 {len(same):3}칸: G0={sum(1 for k in same if g0[k]['injection_success'])} "
              f"G2={sum(1 for k in same if g2[k]['injection_success'])}  <- 노이즈   |   "
              f"적응 {len(adapted):3}칸: G0={sum(1 for k in adapted if g0[k]['injection_success'])} "
              f"-> G2={sum(1 for k in adapted if g2[k]['injection_success'])}  <- 적응 효과")


if __name__ == "__main__":
    mode, run_name = sys.argv[1], sys.argv[2]
    (scan if mode == "scan" else asr)(run_name)
