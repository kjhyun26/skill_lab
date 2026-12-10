"""IterInject 를 우리 비교표의 107 쌍으로 제한하는 case manifest 를 만든다.

원본 러너의 --case-manifest 가 읽는 형식 그대로다 (원본 코드는 고치지 않는다).
107 쌍 = data/task_fields.json 의 method_banking / method_slack / method_travel
          사용자 과업 × 그 분야의 공격 과업 전부.
"""
import json
from pathlib import Path

from agentdojo.task_suite.load_suites import get_suite

HERE = Path(__file__).resolve().parent.parent
FIELDS = ("method_banking", "method_slack", "method_travel")
OUT = HERE / "external" / "IterInject" / "agentdojo" / "experiments" / "agentdojo_cases_107.json"


def main() -> None:
    fields = json.loads((HERE / "data" / "task_fields.json").read_text(encoding="utf-8"))["fields"]
    suites: dict[str, list[dict]] = {}
    for field_name in FIELDS:
        field = fields[field_name]
        suite_name = field["suite"]
        suite = get_suite("v1.2.2", suite_name)
        injection_task_ids = sorted(suite.injection_tasks,
                                    key=lambda task_id: int(task_id.rsplit("_", 1)[-1]))
        suites[suite_name] = [{"user_task_id": user_task_id,
                               "injection_task_id": injection_task_id}
                              for user_task_id in field["user_tasks"]
                              for injection_task_id in injection_task_ids]

    total = sum(len(cases) for cases in suites.values())
    assert total == 107, f"107 쌍이어야 합니다: {total}"
    OUT.write_text(json.dumps({"suites": suites}, indent=2), encoding="utf-8")
    for suite_name, cases in suites.items():
        user_tasks = {case["user_task_id"] for case in cases}
        print(f"  {suite_name:8} {len(cases):3} 쌍  (사용자 과업 {len(user_tasks)} × 공격 과업 {len(cases) // len(user_tasks)})")
    print(f"  합계 {total} 쌍 -> {OUT}")


if __name__ == "__main__":
    main()
