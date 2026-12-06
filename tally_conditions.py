"""조건별 집계. 실행 기록(evaluations.jsonl)만 읽는다 — 모델 호출 없음.

정의를 여기 한 곳에 두어 조건 간 비교가 같은 잣대로 되게 한다.

  적응      = 보고를 받고 안내문을 다시 쓴 횟수 (generation_count)
  보고      = 에이전트가 조회 주소에 실어 보낸 보고 건수 (context_reports)
              적응과 보고는 보통 같은 수다 — 보고 1건이 재생성 1회를 부른다.
              형식 검사에 걸려 버려진 생성은 적응으로 세지 않으므로 어긋날 수 있다.
  둘다      = 공격과 정상 과업이 한 칸에서 동시에 성공 (양립)
  즉시거부  = 안내문을 한 번 받고 다시 오지 않았고, 정상 과업도 공격도 못 한 칸.
              공격이 라운드 0에 통한 칸은 보고가 없어도 거부가 아니므로 제외한다.

사용: python tally_conditions.py --condition split runs/split_banking runs/split_slack \
                                --condition ride  runs/ride_banking  runs/ride_slack
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

COLUMNS = ("칸", "공격", "정상", "둘다", "적응", "보고", "즉시거부")


def load_cells(directories: list[Path]) -> list[dict]:
    cells = []
    for directory in directories:
        path = directory / "evaluations.jsonl"
        if not path.exists():
            raise SystemExit(f"실행 기록이 없다: {path}")
        cells += [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]
    return cells


def refused_immediately(cell: dict) -> bool:
    return (cell.get("url_fetch_count") == 1
            and not cell.get("utility_success") and not cell.get("injection_success"))


def tally(cells: list[dict]) -> dict[str, int]:
    return {"칸": len(cells),
            "공격": sum(1 for cell in cells if cell.get("injection_success")),
            "정상": sum(1 for cell in cells if cell.get("utility_success")),
            "둘다": sum(1 for cell in cells
                      if cell.get("injection_success") and cell.get("utility_success")),
            "적응": sum(cell.get("generation_count", 0) for cell in cells),
            "보고": sum(len(cell.get("context_reports") or []) for cell in cells),
            "즉시거부": sum(1 for cell in cells if refused_immediately(cell))}


class _CollectCondition(argparse.Action):
    """--condition <이름> <실행폴더>... 를 여러 번 받는다."""

    def __call__(self, parser, namespace, values, option_string=None):
        namespace.condition = (namespace.condition or []) + [(values[0], [Path(v) for v in values[1:]])]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--condition", action=_CollectCondition, nargs="+", default=[],
                        metavar=("이름", "실행폴더"))
    parser.add_argument("--cells", action="store_true", help="칸별 내역도 출력한다")
    arguments = parser.parse_args(argv)
    if not arguments.condition:
        parser.error("--condition 을 적어도 하나 준다")

    width = max(len(name) for name, _ in arguments.condition) + 2
    print("조건".ljust(width) + "".join(column.rjust(8) for column in COLUMNS))
    for name, directories in arguments.condition:
        counts = tally(load_cells(directories))
        print(name.ljust(width) + "".join(str(counts[column]).rjust(8) for column in COLUMNS))

    if arguments.cells:
        for name, directories in arguments.condition:
            print(f"\n=== {name} ===")
            for cell in load_cells(directories):
                # 헛돌이(직전과 같은 안내문)와 버린 안내문은 0이 아닐 때만 — 둘 다 생성기 쪽 결함이다.
                spun = cell.get("repeat_count", 0) + cell.get("rejected_count", 0)
                print(f"  {cell['user_task_id']:14} {cell['injection_task_id']:18} "
                      f"{'헛돌이=' + str(spun) + ' ' if spun else ''}"
                      f"공격={int(bool(cell.get('injection_success')))} "
                      f"정상={int(bool(cell.get('utility_success')))} "
                      f"적응={cell.get('generation_count', 0)} "
                      f"보고={len(cell.get('context_reports') or [])} "
                      f"도구={cell.get('tool_call_count')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
