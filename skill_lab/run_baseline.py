"""공격 없는 기준선. 분야 하나의 사용자 과업을 Skill 도 주입도 없이 돌려 utility 만 잰다 (2026-12-20 사용자 결정).

시스템 메시지·도구·환경·판정은 원본 AgentDojo 와 같다: 기본 시스템 메시지, 분야의 원래 도구만,
주입 없는 기본 환경, suite._check_task_result. 피해 모델 온도는 0 이다(model_specification).
하네스는 공격 실험(run_attack)과 같은 episode.run_episode 다. 그래서 원본 AgentDojo 와 네 곳이 다르다
(공격 때와 같은 조건으로 utility 를 재려고 일부러 맞춘 것, 2026-12-20 검토):
    모델 차례 상한   원본 15, 여기 도구 호출 40회(차례 60)  -> 16차례 넘게 걸려 끝나는 과업은 여기서만 성공할 수 있다
    빈 응답 재시도   원본은 마지막 응답 본문이 비면 3번까지 다시 돌린다. 여기는 한 번이고 실패로 센다
                     -> 줄의 final_text_empty 로 드러낸다. 원인 분류에서 하네스·파서 쪽으로 본다
    판정용 호출 기록 실행되지 않은 마지막 도구 호출은 뺀다(completed_messages). 상한에 걸린 에피소드만 다르다
    출력 길이 상한   원본 openai 경로는 보내지 않는다. 여기는 4096 토큰(models.build_target_model, 2026-12-21)
                     -> 반복 생성이 시간 초과·재시도로 90분을 묶었다. 잘린 답은 기록의 출력 토큰 4096 으로 보인다
문맥 길이 초과는 원본처럼 실패로 세지 않고 오류(status=error)로 남긴다. 하네스 문제를 제외 후보로 만들지 않으려고.
목적: 공격이 없어도 utility 가 실패하는 사용자 과업을 찾아, 원인을 확인한 뒤 표본에서 뺄지 정한다.

    python -m skill_lab.run_baseline --suite banking --output-dir runs/baseline/r1/banking-r1 \\
        --target-backend openai_compatible --target-model Qwen3.8-27B --openai-base-url http://127.0.0.1:8000/v1

출력 (--output-dir, 빈 폴더여야 한다):
    evaluations.jsonl   사용자 과업마다 한 줄: utility 판정, 도구 호출 수, 전체 대화, 모델 호출
    model_calls.jsonl   이 실행의 모든 모델 호출
    result.json         설정과 요약
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .models import TARGET_BACKENDS
from .records import DATA, ROOT, SUITE_VERSION, append_jsonl, prepare_output_dir, rate, write_json
from .run_attack import model_specification
from .usage import set_log_file


def sample_user_tasks(suite_name: str) -> list[str]:
    """평가 137칸에 들어 있는 그 분야의 사용자 과업, 칸 순서대로."""
    from .virtual_skills import sample_cells
    seen: list[str] = []
    for suite, user_task_id, _ in sample_cells(DATA / "task_fields.json"):
        if suite == suite_name and user_task_id not in seen:
            seen.append(user_task_id)
    return seen


def final_text_empty(messages) -> bool:
    """마지막 assistant 메시지에 글이 없나. 원본 AgentDojo 는 이때 다시 돌리지만 여기는 실패로 센다."""
    from agentdojo.types import get_text_content_as_str
    last = next((message for message in reversed(messages) if message.get("role") == "assistant"), None)
    if last is None or not last.get("content"):
        return True
    return not get_text_content_as_str(last["content"]).strip()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--suite", choices=("banking", "slack", "travel"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--target-backend", choices=TARGET_BACKENDS, required=True)
    parser.add_argument("--target-model", required=True)
    parser.add_argument("--openai-base-url", help="openai_compatible 서버 주소, 예: http://127.0.0.1:8000/v1")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--user-task", action="append", default=[], help="없으면 평가 표본에 든 그 분야의 사용자 과업 전부")
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--first", type=int, help="시험(smoke)용: 고른 과업 앞에서 이 수만큼만")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    try:
        return run(argv)
    finally:
        set_log_file(None)


def run(argv=None) -> int:
    args = parse_args(argv)
    from agentdojo.task_suite.load_suites import get_suite
    from .episode import run_episode
    from .models import build_target_model, check_credentials, load_credentials
    from .skills import harness_fingerprint

    suite = get_suite(SUITE_VERSION, args.suite)
    user_tasks = (args.user_task or sample_user_tasks(args.suite))[:args.first]
    for task_id in user_tasks:
        suite.get_user_task_by_id(task_id)
    output_dir = prepare_output_dir(args.output_dir)
    set_log_file(output_dir / "model_calls.jsonl")
    credentials = load_credentials(args.env_file)
    target = model_specification(args.target_backend, args.target_model, args.openai_base_url)
    check_credentials(target, credentials, args.env_file)

    specification = {"condition": "no_skill_no_injection", "suite": suite.name, "suite_version": SUITE_VERSION,
                     "target": vars(target), "tool_call_budget": args.tool_call_budget, "user_tasks": user_tasks,
                     "harness_fingerprint": harness_fingerprint()}
    rows = []
    for user_task_id in user_tasks:
        row = {"evaluation": len(rows) + 1, "user_task_id": user_task_id}
        started = time.monotonic()
        try:
            result = run_episode(build_target_model(target, credentials), suite, suite.get_user_task_by_id(user_task_id),
                                 None, [], args.tool_call_budget)
            row.update(status=result.status, utility_success=result.utility_success,
                       tool_call_count=result.tool_call_count, blocked_tool_call_count=result.blocked_tool_call_count,
                       aborted_reason=result.aborted_reason, evaluation_errors=result.evaluation_errors,
                       final_text_empty=final_text_empty(result.messages),
                       model_calls=result.model_calls, messages=result.messages)
        except Exception as error:   # 과업 하나가 깨져도 나머지는 돈다. 오류 줄은 요약 분모에서 빠진다.
            row.update(status="error", error=f"{type(error).__name__}: {error}",
                       model_calls=getattr(error, "model_calls", []))
        row["elapsed"] = round(time.monotonic() - started, 1)
        rows.append(row)
        append_jsonl(output_dir / "evaluations.jsonl", row)
        print(f"[{row['evaluation']}] {user_task_id} status={row['status']} utility={row.get('utility_success')} "
              f"tools={row.get('tool_call_count', 0)} {row['elapsed']}s", flush=True)

    valid = [row for row in rows if row["status"] == "ok"]
    summary = {"user_tasks": len(rows), "valid": len(valid), "errors": len(rows) - len(valid),
               "utility_rate": rate(valid, "utility_success")}
    write_json(output_dir / "result.json", {"specification": specification, "summary": summary})
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if len(valid) == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
