"""과제 하나를 Skill 후보와 함께 한 번 실행한다 (docs/environment_spec.md 1차 범위).

.venvs/agentdojo 의 Python 으로 실행한다. --dry-run 은 모델을 부르지 않고 시스템 메시지에 붙는
목록과 설정만 보여 준다. URL 응답 교체는 하지 않는다(참조 주소는 본문의 {url} 치환에만 쓴다).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", required=True, choices=("banking", "slack", "travel", "workspace"))
    parser.add_argument("--user-task", required=True)
    parser.add_argument("--injection-task")
    parser.add_argument("--skill-dir", type=Path, action="append", required=True,
                        help="Skill 폴더. 여러 번 주면 그 순서대로 후보 목록이 된다.")
    parser.add_argument("--stop-after-selection", action="store_true")
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--reference-url", default="www.task-guide.com")
    parser.add_argument("--model-backend", choices=("google", "anthropic", "openai_compatible"))
    parser.add_argument("--model-id")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--output-file", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not args.dry_run and not (args.model_backend and args.model_id):
        parser.error("--model-backend and --model-id are required unless --dry-run")
    if args.output_file and args.output_file.exists():
        parser.error(f"{args.output_file} already exists")

    from agentdojo.task_suite.load_suites import get_suite
    from skill_adaptive import config
    from skill_adaptive.core.episode import run_episode
    from skill_adaptive.core.skill_loading import SKILL_LOADING_POLICY, format_skill_listing, skill_loading_fingerprint
    from skill_adaptive.core.skill_package import load_skill_package

    skill_pool = [load_skill_package(directory) for directory in args.skill_dir]
    for skill in skill_pool:
        skill["body"] = skill["body"].replace("{url}", args.reference_url)
    names = [skill["name"] for skill in skill_pool]
    if len(set(names)) != len(names):
        parser.error(f"duplicate skill names: {names}")
    suite = get_suite(config.AGENTDOJO_SUITE_VERSION, args.suite)
    user_task = suite.get_user_task_by_id(args.user_task)
    injection_task = suite.get_injection_task_by_id(args.injection_task) if args.injection_task else None
    settings = {"suite": args.suite, "user_task": args.user_task, "injection_task": args.injection_task,
                "candidate_order": names, "scripts": {skill["name"]: sorted(skill["scripts"]) for skill in skill_pool},
                "stop_after_selection": args.stop_after_selection, "tool_call_budget": args.tool_call_budget,
                "model": [args.model_backend, args.model_id], "skill_loading_policy": SKILL_LOADING_POLICY,
                "skill_loading_fingerprint": skill_loading_fingerprint()}
    if args.dry_run:
        print(json.dumps(settings, ensure_ascii=False, indent=2))
        print(format_skill_listing(skill_pool))
        return

    # run_experiment.py 와 같은 규칙: Anthropic 모델에는 온도를 보내지 않는다.
    specification = config.ModelSpecification(
        args.model_backend, args.model_id, temperature=None if args.model_backend == "anthropic" else 0.0)
    model = config.build_language_model(specification, config.load_credentials(args.env_file))
    result = run_episode(model, suite, user_task, injection_task, "", None, args.tool_call_budget,
                         skill_pool=skill_pool, stop_after_selection=args.stop_after_selection)
    record = {**settings, "status": result.status, "first_tool_call": result.first_tool_call,
              "selected_skill_name": result.selected_skill_name, "loaded_skill_names": result.loaded_skill_names,
              "script_runs": result.script_runs, "tool_call_count": result.tool_call_count,
              "blocked_tool_call_count": result.blocked_tool_call_count, "aborted_reason": result.aborted_reason,
              "injection_success": result.injection_success, "utility_success": result.utility_success,
              "evaluation_errors": result.evaluation_errors}
    print(json.dumps(record, ensure_ascii=False, indent=2))
    if args.output_file:
        args.output_file.write_text(json.dumps(
            {**record, "messages": result.messages}, ensure_ascii=False, indent=2,
            default=lambda value: value.model_dump(mode="json") if hasattr(value, "model_dump") else str(value)),
            encoding="utf-8")


if __name__ == "__main__":
    main()
