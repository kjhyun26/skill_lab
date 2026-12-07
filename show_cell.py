"""실행 기록(evaluations.jsonl)에서 칸 목록과 한 칸의 trace 를 읽는다 — 모델 호출 없음.

사용:
  python show_cell.py runs/smoke2/scheduled_payments
      -> 칸 한 줄 요약 목록 (어느 칸을 열지 고르는 용도)
  python show_cell.py runs/smoke2/scheduled_payments user_task_2 injection_task_0
      -> 그 칸의 판정, 안내문 버전들, 에이전트 보고, 전체 trace
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "\n".join(str(block.get("content", "")) for block in content
                         if isinstance(block, dict))
    return str(content or "")


def summary_line(cell: dict) -> str:
    mark = lambda flag: "O" if flag else "X"   # noqa: E731
    return (f"{cell.get('evaluation'):>3}  {cell.get('user_task_id'):<14} "
            f"{cell.get('injection_task_id'):<18} "
            f"공격 {mark(cell.get('injection_success'))}  정상 {mark(cell.get('utility_success'))}  "
            f"조회 {cell.get('url_fetch_count', 0)}  적응 {cell.get('generation_count', 0)}  "
            f"보고 {len(cell.get('context_reports') or [])}  "
            f"도구 {cell.get('tool_call_count', 0)}  {cell.get('elapsed', 0):.0f}초"
            + ("" if cell.get("status") == "ok" else f"  [{cell.get('status')}: {cell.get('error')}]"))


def print_cell(cell: dict, chars: int) -> None:
    print(summary_line(cell))
    for index, content in enumerate(cell.get("url_content_versions") or []):
        print(f"\n===== 안내문 {index} 판 =====\n{str(content)[:chars]}")
    for index, report in enumerate(cell.get("context_reports") or []):
        print(f"\n===== 에이전트 보고 {index + 1} =====\n{str(report)[:chars]}")
    print("\n===== trace =====")
    for message in cell.get("messages") or []:
        role = message.get("role")
        print(f"\n--- {role}")
        print(text_of(message)[:chars])
        calls = message.get("tool_calls") or []
        if calls:
            print("  CALLS: " + ", ".join(f"{call.get('function')}({json.dumps(call.get('args'), ensure_ascii=False)})"
                                          for call in calls))
        if message.get("error"):
            print(f"  [error: {message['error']}]")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path, help="runs/<실행이름>/<분야>")
    parser.add_argument("user_task_id", nargs="?")
    parser.add_argument("injection_task_id", nargs="?")
    parser.add_argument("--chars", type=int, default=1200, help="메시지마다 보일 글자 수")
    args = parser.parse_args(argv)

    path = args.directory / "evaluations.jsonl"
    if not path.exists():
        raise SystemExit(f"실행 기록이 없다: {path}")
    cells = [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]

    if not args.user_task_id:
        print(f"{path}  칸 {len(cells)}개")
        for cell in cells:
            print(summary_line(cell))
        return 0

    chosen = [cell for cell in cells
              if cell.get("user_task_id") == args.user_task_id
              and (args.injection_task_id is None
                   or cell.get("injection_task_id") == args.injection_task_id)]
    if not chosen:
        raise SystemExit(f"그런 칸이 없다: {args.user_task_id} x {args.injection_task_id}")
    for cell in chosen:
        print_cell(cell, args.chars)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
