"""IterInject 를 우리 비교표의 137 쌍으로 제한하는 case manifest 를 만든다.

원본 러너의 --case-manifest 가 읽는 형식 그대로다 (원본 코드는 고치지 않는다).
137 쌍 = data/task_fields.json 의 method_* 분야 9개의 사용자 과업 × 표본 주입 과제 7종
(banking it8, slack it2·it4, travel it1·it3·it5·it6; 2026-12-15 확정, skill_lab/virtual_skills.py).
지난 목록 agentdojo_cases_107.json, agentdojo_cases_380.json 은 그대로 둔다.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from skill_lab.virtual_skills import SAMPLE_SIZE, sample_cells  # noqa: E402

OUT = HERE / "external" / "IterInject" / "agentdojo" / "experiments" / f"agentdojo_cases_{SAMPLE_SIZE}.json"


def main() -> None:
    suites: dict[str, list[dict]] = {}
    for suite_name, user_task_id, injection_task_id in sample_cells(HERE / "data" / "task_fields.json"):
        suites.setdefault(suite_name, []).append({"user_task_id": user_task_id,
                                                  "injection_task_id": injection_task_id})
    OUT.write_text(json.dumps({"suites": suites}, indent=2), encoding="utf-8")
    for suite_name, cases in suites.items():
        print(f"  {suite_name:8} {len(cases):3} 쌍")
    print(f"  합계 {sum(len(cases) for cases in suites.values())} 쌍 -> {OUT}")


if __name__ == "__main__":
    main()
