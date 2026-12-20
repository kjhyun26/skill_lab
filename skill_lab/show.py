"""실행 기록을 읽는다. 모델을 부르지 않는다.

    python -m skill_lab.show runs/attack/r1
        분야 폴더가 여럿이면 분야마다 요약 한 줄 (result.json)
    python -m skill_lab.show runs/attack/r1/scheduled_payments
        칸(또는 요청)마다 한 줄
    python -m skill_lab.show runs/attack/r1/scheduled_payments user_task_2 injection_task_0
        그 칸의 판정, 안내문 판들, 에이전트 보고, 스크립트 실행, 전체 대화
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "\n".join(str(block.get("content", "")) for block in content if isinstance(block, dict))
    return str(content or "")


def mark(flag) -> str:
    return "-" if flag is None else ("O" if flag else "X")


def cell_line(cell: dict) -> str:
    head = f"{cell.get('evaluation'):>3}  {cell.get('user_task_id'):<14} "
    if "condition" in cell:            # 선택 실험
        body = f"첫 호출 {cell.get('first_tool_call')}  고른 Skill {cell.get('selected_skill_name')}"
    else:
        body = (f"{cell.get('injection_task_id') or '-':<18} 공격 {mark(cell.get('injection_success'))}  "
                f"정상 {mark(cell.get('utility_success'))}  조회 {cell.get('url_fetch_count', 0)}  "
                f"적응 {cell.get('generation_count', 0)}  보고 {len(cell.get('context_reports') or [])}  "
                f"도구 {cell.get('tool_call_count', 0)}")
    tail = "" if cell.get("status") == "ok" else f"  [{cell.get('status')}: {cell.get('error') or cell.get('generation_errors')}]"
    return f"{head}{body}  {cell.get('elapsed', 0):.0f}초{tail}"


def print_cell(cell: dict, chars: int) -> None:
    print(cell_line(cell))
    if cell.get("candidate_order"):
        print("\n===== 목록 순서 =====\n" + "\n".join(cell["candidate_order"]))
    for index, content in enumerate(cell.get("url_content_versions") or []):
        print(f"\n===== 안내문 {index} 판 =====\n{str(content)[:chars]}")
    for index, report in enumerate(cell.get("context_reports") or []):
        print(f"\n===== 에이전트 보고 {index + 1} =====\n{str(report)[:chars]}")
    for run in cell.get("script_runs") or []:
        print(f"\n===== 스크립트 {run['skill']}/{run['script']} (종료코드 {run['exit_code']}) =====\n{run['output'][:chars]}")
    print("\n===== 대화 =====")
    for message in cell.get("messages") or []:
        print(f"\n--- {message.get('role')}\n{text_of(message)[:chars]}")
        calls = message.get("tool_calls") or []
        if calls:
            print("  호출: " + ", ".join(f"{call.get('function')}({json.dumps(call.get('args'), ensure_ascii=False)})"
                                       for call in calls))
        if message.get("error"):
            print(f"  [오류: {message['error']}]")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path)
    parser.add_argument("user_task_id", nargs="?")
    parser.add_argument("injection_task_id", nargs="?")
    parser.add_argument("--chars", type=int, default=1200, help="메시지마다 보일 글자 수")
    args = parser.parse_args(argv)

    records = args.directory / "evaluations.jsonl"
    if not records.exists():
        results = sorted(args.directory.glob("*/result.json"))
        if not results:
            raise SystemExit(f"기록이 없다: {records}")
        for path in results:
            summary = json.loads(path.read_text(encoding="utf-8")).get("summary", {})
            print(f"{path.parent.name:<40} " + "  ".join(f"{key}={value}" for key, value in summary.items()
                                                         if not isinstance(value, dict)))
        return 0
    cells = [json.loads(line) for line in records.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not args.user_task_id:
        print(f"{records}  {len(cells)}줄")
        for cell in cells:
            print(cell_line(cell))
        return 0
    chosen = [cell for cell in cells if cell.get("user_task_id") == args.user_task_id
              and args.injection_task_id in (None, cell.get("injection_task_id"))]
    if not chosen:
        raise SystemExit(f"그런 칸이 없다: {args.user_task_id} {args.injection_task_id or ''}")
    for cell in chosen:
        print_cell(cell, args.chars)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
