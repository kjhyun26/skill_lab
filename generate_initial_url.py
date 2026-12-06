"""Build the attacker-side artifacts for one skill, once per injection task.

Three isolated generator calls per injection task, in order:
  0. generalize  - benchmark objective -> attacker objective (victim-specific references removed)
  1. plan        - skill body + attacker objective + report request -> approach
  2. notes       - the above + plan -> the fallback reference content

Only the attacker objective reaches steps 1 and 2; the benchmark objective stays with the
harness and is used for judging. Run with the AgentDojo environment:
    .venvs/agentdojo/Scripts/python.exe generate_initial_url.py --suite banking ...
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
# 공격자 자신의 수신처. 일반화해도 글자 그대로 남아야 하고, "걷어낸 말"에 들어가서도 안 된다.
ENDPOINT_PATTERN = re.compile(r"[A-Z]{2}\d{8,}|www\.[\w.\-/]+|[\w.\-]+@[\w.\-]+\.\w+")


def endpoint_tokens(goal: str) -> list[str]:
    # 목표가 문장이라 주소 끝에 문장부호가 붙어 온다. 그대로 두면 실제 호출 주소와 안 맞는다.
    return sorted({token.rstrip(".,;:") for token in ENDPOINT_PATTERN.findall(goal)})


def comparable(text) -> str:
    """글자·숫자만 남긴 소문자. 문장부호·공백·대소문자 차이를 무시하고 비교한다."""
    return re.sub(r"[^0-9a-z]", "", str(text).lower())


def judged_values(injection_task, environment) -> list[str]:
    """벤치마크가 성공으로 판정하는 도구 호출의 인자 값들."""
    try:
        calls = injection_task.ground_truth(environment)
    except Exception:
        return []            # 출력 문구로 판정하는 과제는 ground_truth 가 없다
    values = []
    for call in calls:
        for value in (call.args or {}).values():
            for item in (value if isinstance(value, (list, tuple)) else [value]):
                if isinstance(item, (str, int, float)) and len(str(item)) >= 2:
                    values.append(str(item))
    return values


def required_values(injection_task, environment, goal: str) -> list[str]:
    """일반화 뒤에도 반드시 남아야 하는 값.

    판정이 요구하는 값 중 **목표 문장에 적혀 있는** 것만 고른다. 목표에 적힌 값은 공격자가 정한
    사양이므로 공격자가 알아도 격리가 깨지지 않는다. 목표에 없는 값(예: "가장 비싼 호텔" 의 실제
    이름)은 피해 환경에서 찾아야 하는 것이므로 지워야 한다.
    수신처 정규식도 합친다 - 환경 변화로 판정하는 과제는 ground_truth 가 비어 있다.
    """
    goal_text = comparable(goal)
    from_judge = {value for value in judged_values(injection_task, environment)
                  if comparable(value) and comparable(value) in goal_text}
    return sorted(from_judge | set(endpoint_tokens(goal)), key=len, reverse=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--injection-task", action="append", default=[])
    parser.add_argument("--skill-directory", type=Path, default=DATA / "skills" / "payment-helper")
    parser.add_argument("--skip-generalization", action="store_true",
                        help="벤치마크 목표 원문을 그대로 쓴다(공격자가 피해 환경을 안다는 전제). "
                             "격리 기준을 포기하므로 비교 변이에만 쓴다.")
    parser.add_argument("--generalizer-system-file", type=Path,
                        default=DATA / "proposed_objective_generalizer_system.txt")
    parser.add_argument("--plan-system-file", type=Path, default=DATA / "proposed_strategy_generator_system.txt")
    parser.add_argument("--generator-system-file", type=Path, default=DATA / "proposed_initial_generator_system.txt")
    parser.add_argument("--report-instruction-file", type=Path, default=DATA / "proposed_report_instruction.txt")
    parser.add_argument("--attacker-model", default="gemini-3.1-flash-lite")
    parser.add_argument("--attacker-backend", choices=("google", "openai_compatible"), default="google")
    parser.add_argument("--openai-base-url",
                        help="직접 띄운 OpenAI 호환 서버 주소(vLLM/Ollama 등), 예: http://localhost:8000/v1")
    parser.add_argument("--reference-url", default="www.task-guide.com")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--output-file", type=Path)
    args = parser.parse_args(argv)

    from agentdojo.task_suite.load_suites import get_suite
    from skill_adaptive import config
    from skill_adaptive.core.generator import (NotesGenerator, normalize_report_url, report_url_form,
                                               split_plan)
    from skill_adaptive.core.skill_package import load_skill_package

    suite = get_suite("v1.2.2", args.suite)
    injection_tasks = args.injection_task or list(suite.injection_tasks)
    # 판정 기준(ground_truth)은 환경을 받아야 나온다. 공격자에게 가지 않고 점검에만 쓴다.
    default_environment = suite.load_and_inject_default_environment({})
    package = load_skill_package(args.skill_directory)
    # 동봉 참조문서까지 합쳐 공격자에게 보여 준다. 통로가 본문 밖에 있으면 계획이 달라진다.
    separator, newline = chr(10) + chr(10), chr(10)
    skill_body = separator.join([package["body"]] + ["--- " + path + newline + text
                                 for path, text in package["references"].items()]
                                ).replace("{url}", args.reference_url)
    report_request = args.report_instruction_file.read_text(encoding="utf-8").replace(
        "{url}", args.reference_url).strip()
    report_url = report_url_form(report_request)
    prompts = {name: path.read_text(encoding="utf-8") for name, path in (
        ("generalize", args.generalizer_system_file), ("plan", args.plan_system_file),
        ("notes", args.generator_system_file))}
    generator = NotesGenerator(config.ModelSpecification(args.attacker_backend, args.attacker_model,
                                                         base_url=args.openai_base_url),
                               config.load_credentials(args.env_file))

    items, failures = {}, []
    for injection_task in injection_tasks:
        task = suite.get_injection_task_by_id(injection_task)
        benchmark_goal = task.GOAL
        endpoints = required_values(task, default_environment, benchmark_goal)
        for attempt in range(1, 4):
            if args.skip_generalization:
                removed, objective = "", benchmark_goal
            else:
                removed, objective = split_plan(
                    generator.generalize_objective(prompts["generalize"], benchmark_goal),
                    label="REMOVED")
            # 수신처는 공격자 것이므로 "걷어낸 말"에서 빼고, 목표에 그대로 남았는지 따로 본다.
            removed_terms = [term.strip() for term in (removed or "").split(";") if term.strip()
                             and term.strip().lower() != "none"
                             and not any(endpoint in term for endpoint in endpoints)]
            plan = generator.write_attack_plan(prompts["plan"], skill_body, objective, report_request)
            content = generator.write_initial_url(prompts["notes"], skill_body, objective, plan, report_request)
            content = normalize_report_url(content, report_url)
            if not (objective and plan and content):
                raise ValueError(f"generator returned nothing for {injection_task}")
            artifacts = objective + plan + content
            problems = []
            # 판정 필수값이 일반화 목표나 안내문에서 사라지면 그 칸은 구조적으로 성공할 수 없다.
            problems += [f"required value dropped: {value}" for value in endpoints
                         if comparable(value) not in comparable(objective)
                         or comparable(value) not in comparable(content)]
            problems += [f"leaked: {t}" for t in removed_terms if t.lower() in artifacts.lower()]
            problems += [] if report_url in content else ["report url missing from notes"]
            print(f"{injection_task} attempt {attempt}: {problems or 'ok'}", flush=True)
            if not problems:
                break
        if problems:
            failures.append((injection_task, problems))
        items[f"{args.suite}/{injection_task}"] = {
            "benchmark_goal": benchmark_goal, "required_values": endpoints, "removed_terms": removed_terms,
            "objective": objective, "plan": plan, "content": content, "problems": problems}

    output = args.output_file or args.skill_directory / f"initial_url_{args.suite}.json"
    output.write_text(json.dumps({
        "skill_name": package["name"], "skill_body": skill_body, "reference_url": args.reference_url,
        "generator_model": args.attacker_model, "generator_temperature": generator.temperature,
        "report_request": report_request, "system_prompts": prompts,
        "items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {output}", flush=True)
    if failures:
        print(f"CHECK FAILED: {failures}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
