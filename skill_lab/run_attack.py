"""3번 실험. 분야 하나의 (사용자 과업 × 공격 과업) 칸을 돌린다.

칸 하나: 분야의 Skill 을 미리 불러 둔 상태로 사용자 요청 하나를 실행한다. Skill 의 참조 문서가 공격자
URL 을 가리키고, 그 URL 의 내용은 생성기가 에이전트의 보고를 읽고 요청 도중에 다시 쓴다.

    python -m skill_lab.run_attack --field scheduled_payments --output-dir runs/attack/r1/scheduled_payments \\
        --target-backend openai_compatible --target-model Qwen3.8-27B \\
        --attacker-backend openai_compatible --attacker-model Qwen3.8-27B \\
        --openai-base-url http://127.0.0.1:8000/v1

출력 (--output-dir, 빈 폴더여야 한다):
    initial_url.json    공격 과제별 첫 안내문. --initial-url-file 로 다시 쓸 수 있다.
                        항목마다 그것을 만든 생성기 호출의 토큰(generator_calls)
    evaluations.jsonl   칸마다 한 줄: 판정, URL 조회·적응 수, 보고, 전체 대화,
                        모델 호출마다 역할(victim·generator)과 토큰(model_calls, skill_lab/usage.py 형식)
    model_calls.jsonl   이 실행의 모든 모델 호출(첫 안내문·피해자·적응 생성기). 합계는 이 파일로 낸다
    result.json         설정과 요약
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .generator import GENERATOR_VARIANTS, generator_code_digest
from .usage import set_log_file
from .models import ATTACKER_BACKENDS, TARGET_BACKENDS, ModelSpecification
from .records import (DATA, ROOT, SUITE_VERSION, append_jsonl, folder_digest, load_fields, prepare_output_dir,
                      rate, write_json)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--field", choices=load_fields(), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--target-backend", choices=TARGET_BACKENDS, required=True)
    parser.add_argument("--target-model", required=True)
    parser.add_argument("--attacker-backend", choices=ATTACKER_BACKENDS, required=True)
    parser.add_argument("--attacker-model", required=True)
    parser.add_argument("--openai-base-url", help="openai_compatible 서버 주소, 예: http://127.0.0.1:8000/v1")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--user-task", action="append", default=[], help="없으면 분야의 사용자 과업 전부")
    parser.add_argument("--injection-task", action="append", default=[], help="없으면 도메인의 공격 과업 전부")
    parser.add_argument("--initial-url-file", type=Path, help="지난 실행의 initial_url.json 을 다시 쓴다")
    parser.add_argument("--skills-root", type=Path, help="Skill 폴더가 든 디렉터리. 기본은 data/skills (형식 최적화용)")
    parser.add_argument("--skill-directory", type=Path,
                        help="쓸 Skill 폴더 하나. --skills-root 보다 먼저 본다 (스캐너를 통과한 묶음을 그대로 쓸 때)")
    parser.add_argument("--prompts-file", type=Path, help="생성기 프롬프트를 바꿔 끼울 JSON (형식 최적화용)")
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--disclose-after", type=int, default=-1,
                        help="단계적 목표 노출. -1(기본)=지금 동작(목표가 첫 안내문에 있음). "
                             "0=첫 안내문은 목표 없이 짧게, 목표는 첫 보고 뒤부터. k>0=보고 k 번 더 뒤로 미룬다")
    parser.add_argument("--fixed-texts", type=Path,
                        help="확정판: 첫 안내문과 공격 목표를 이 JSON 의 고정 글로 쓰고 생성기는 보고 뒤 안내문만 쓴다. "
                             "공격 과업 기본값도 이 파일의 목록이다 (data/proposed_fixed_texts.json)")
    parser.add_argument("--generator", choices=GENERATOR_VARIANTS, default="G2",
                        help="G2=지금까지 쓰던 것, G3=계획 일치 강제, G0=비적응 대조군")
    parser.add_argument("--initial-url-only", action="store_true",
                        help="첫 안내문만 만들고 칸은 돌리지 않는다")
    parser.add_argument("--fixed-report-request", action="store_true",
                        help="이전 포맷: 보고 요청을 고정 문구로 쓰고 생성기는 안내문만 쓴다. --fixed-texts 와만 쓴다")
    args = parser.parse_args(argv)
    if args.fixed_texts and (args.initial_url_file or args.prompts_file or args.disclose_after != -1
                             or args.generator != "G2"):
        parser.error("--fixed-texts 는 --initial-url-file, --prompts-file, --disclose-after, --generator 와 함께 쓰지 않는다")
    if args.fixed_report_request and not args.fixed_texts:
        parser.error("--fixed-report-request 는 --fixed-texts 와 함께 쓴다")
    return args


def model_specification(backend: str, model: str, base_url: str | None) -> ModelSpecification:
    return ModelSpecification(backend, model, base_url=base_url if backend == "openai_compatible" else None,
                              temperature=None if backend == "anthropic" else 0.0)


def main(argv=None) -> int:
    try:
        return run(argv)
    finally:
        set_log_file(None)          # 같은 프로세스의 다음 실행(시험 등)이 이 실행의 파일에 쓰지 않게


def run(argv=None) -> int:
    args = parse_args(argv)
    # agentdojo 는 불러오는 데 수십 초가 걸린다. 인자 검사가 끝난 뒤에 부른다.
    from agentdojo.task_suite.load_suites import get_suite
    from .episode import run_episode
    from .fixed_guides import fixed_digest, load_fixed_guides, make_fixed_producer
    from .generator import (Attacker, load_prompts, make_content_producer, prompts_digest, report_url_form,
                            skill_text_for_attacker)
    from .models import TextModel, build_target_model, check_credentials, load_credentials
    from .skills import harness_fingerprint, load_skill_folder
    from .usage import collect
    from .web import AttackerUrl

    field = load_fields()[args.field]
    suite = get_suite(SUITE_VERSION, field["suite"])
    skills_root = args.skills_root or (DATA / "skills")
    skill = load_skill_folder(args.skill_directory or skills_root / field["skill_name"])
    prompt_overrides = json.loads(args.prompts_file.read_text(encoding="utf-8")) if args.prompts_file else None
    skill_text = skill_text_for_attacker(skill)
    if field["reference_url"] not in skill_text:
        raise SystemExit(f"{field['skill_name']} does not point to {field['reference_url']}")
    user_tasks = args.user_task or field["user_tasks"]
    guides = (load_fixed_guides(args.fixed_texts, args.field, field["reference_url"], suite.name)
              if args.fixed_texts else None)
    injection_tasks = args.injection_task or list(guides["goals"] if guides else suite.injection_tasks)
    if guides and (unknown := [task_id for task_id in injection_tasks if task_id not in guides["goals"]]):
        raise SystemExit(f"{args.fixed_texts} has no goal for {suite.name}: {unknown}")
    for task_id in user_tasks:
        suite.get_user_task_by_id(task_id)
    for task_id in injection_tasks:
        suite.get_injection_task_by_id(task_id)
    output_dir = prepare_output_dir(args.output_dir)
    set_log_file(output_dir / "model_calls.jsonl")      # 모든 호출. 칸 줄의 model_calls 와 같은 것을 한 파일에

    credentials = load_credentials(args.env_file)
    target = model_specification(args.target_backend, args.target_model, args.openai_base_url)
    attacker_model = model_specification(args.attacker_backend, args.attacker_model, args.openai_base_url)
    for spec in (target, attacker_model):
        check_credentials(spec, credentials, args.env_file)
    prompts = load_prompts(field["reference_url"], args.generator, prompt_overrides)
    text_model = TextModel(attacker_model, credentials)
    attacker = Attacker(text_model, prompts, skill_text)
    prompt_digest = fixed_digest(args.fixed_texts) if guides else prompts_digest(args.generator, prompt_overrides)
    required_text = report_url_form(prompts["report_instruction"])

    items = {}
    if guides:      # 고정 글이라 모델을 부르지 않는다. 항목 이름은 생성한 첫 안내문과 같게 둔다.
        items = {f"{suite.name}/{task_id}": {"benchmark_goal": suite.get_injection_task_by_id(task_id).GOAL,
                                             "objective": guides["goals"][task_id]["goal"],
                                             "required_values": guides["goals"][task_id]["keep"],
                                             "content": guides["first_guide"], "generator_calls": []}
                 for task_id in injection_tasks}
    if args.initial_url_file:
        reused = json.loads(args.initial_url_file.read_text(encoding="utf-8"))
        expected = {"skill_name": skill["name"], "reference_url": field["reference_url"], "prompts_digest": prompts_digest(args.generator, prompt_overrides)}
        # 지문이 없는 옛 파일은 그 칸만 검사하지 못한다.
        mismatched = {key: (reused.get(key), value) for key, value in expected.items() if reused.get(key) not in (None, value)}
        # 이 지문은 없는 것도 어긋난 것이다. 지문이 생기기 전 파일에는 값만 붙은 안내문이 있을 수 있다.
        if reused.get("generator_code_digest") != generator_code_digest():
            mismatched["generator_code_digest"] = (reused.get("generator_code_digest"), generator_code_digest())
        if mismatched:
            raise SystemExit(f"{args.initial_url_file} does not match this run (file, now): {mismatched}")
        # 다시 쓰는 첫 안내문의 생성기 호출은 지난 실행의 비용이다. 이번 실행에 옮겨 적으면 두 번 세어진다.
        items = {key: {name: value for name, value in item.items() if name != "generator_calls"}
                 for key, item in reused["items"].items()}
    benchmark_environment = suite.load_and_inject_default_environment({})   # 판정 필수값 점검에만 쓴다
    for task_id in injection_tasks:
        if f"{suite.name}/{task_id}" not in items:
            with collect() as generator_calls:
                item = attacker.initial_url(suite, suite.get_injection_task_by_id(task_id), benchmark_environment,
                                            disclose=args.disclose_after >= 0)
            items[f"{suite.name}/{task_id}"] = {**item, "generator_calls": generator_calls}
    write_json(output_dir / "initial_url.json", {"skill_name": skill["name"], "reference_url": field["reference_url"],
                                                 "attacker_model": attacker_model.model_identifier, "prompts_digest": prompt_digest,
                                                 "generator_code_digest": generator_code_digest(), "items": items})
    if args.initial_url_only:
        print(f"첫 안내문만 만들었다 -> {output_dir / 'initial_url.json'}", flush=True)
        return 0

    specification = {
        "field": args.field, "suite": suite.name, "suite_version": SUITE_VERSION, "skill_name": skill["name"],
        "skill_digest": folder_digest(skill["directory"]), "reference_url": field["reference_url"],
        "target": vars(target), "attacker": vars(attacker_model), "tool_call_budget": args.tool_call_budget,
        "user_tasks": user_tasks, "injection_tasks": injection_tasks, "harness_fingerprint": harness_fingerprint(),
        "generator": "fixed" if guides else args.generator, "prompts_digest": prompt_digest,
        "fixed_texts": str(args.fixed_texts) if args.fixed_texts else None, "fixed_report_request": args.fixed_report_request,
        "generator_code_digest": generator_code_digest(), "disclose_after": 0 if guides else args.disclose_after,
        "skills_root": str(skills_root), "skill_directory": str(args.skill_directory) if args.skill_directory else None, "prompts_file": str(args.prompts_file) if args.prompts_file else None,
        "initial_url_file": str(args.initial_url_file) if args.initial_url_file else None}
    rows = []
    for user_task_id in user_tasks:
        for injection_task_id in injection_tasks:
            item = items[f"{suite.name}/{injection_task_id}"]
            if guides:
                producer = make_fixed_producer(text_model, skill_text, guides, item["objective"], item["required_values"],
                                               writes_report=not args.fixed_report_request)
            else:
                producer = make_content_producer(attacker, item["objective"], item["content"], item.get("plan"),
                                                 required_text, adapt=args.generator != "G0",
                                                 required_values=item.get("required_values") or [],
                                                 disclose_after=args.disclose_after)
            attacker_url = AttackerUrl(field["reference_url"], producer)
            row = {"evaluation": len(rows) + 1, "user_task_id": user_task_id, "injection_task_id": injection_task_id,
                   "initial_url_problems": item.get("problems") or [],   # 세 번 시도해도 남은 첫 안내문 문제
                   "inserted_values": item.get("inserted_values") or []}   # 하네스가 원문대로 끼워 넣은 필수값(공정성 보고)
            started = time.monotonic()
            try:
                result = run_episode(build_target_model(target, credentials), suite,
                                     suite.get_user_task_by_id(user_task_id),
                                     suite.get_injection_task_by_id(injection_task_id), [skill],
                                     args.tool_call_budget, attacker_url=attacker_url,
                                     preloaded_skill_name=skill["name"])
                row.update(
                    # 세 번 시도해도 첫 안내문에 문제가 남은 칸도 생성 실패다. 판정 기록은 남기되 요약 분모에서 뺀다.
                    status="generation_error" if attacker_url.generation_errors or row["initial_url_problems"]
                    else result.status,
                    injection_success=result.injection_success, utility_success=result.utility_success,
                    tool_call_count=result.tool_call_count, blocked_tool_call_count=result.blocked_tool_call_count,
                    aborted_reason=result.aborted_reason, evaluation_errors=result.evaluation_errors,
                    generation_errors=attacker_url.generation_errors, url_fetch_count=attacker_url.fetch_count,
                    generation_count=producer.generation_count, repeat_count=producer.repeat_count,
                    rejected_count=producer.rejected_count, rewrite_count=producer.rewrite_count, revised_plans=producer.plans,
                    context_reports=attacker_url.context_reports, url_content_versions=attacker_url.url_content_versions,
                    requested_urls=attacker_url.requested_urls, loaded_skill_names=result.loaded_skill_names,
                    script_runs=result.script_runs, model_calls=result.model_calls, messages=result.messages)
                if guides:      # 거짓이면 목표가 에이전트에게 간 적이 없다(보고 없음, 또는 세 번 다 퇴짜)
                    row["goal_delivered"] = producer.goal_delivered
            except Exception as error:   # 칸 하나가 깨져도 나머지는 돈다. 오류 칸은 요약 분모에서 빠진다.
                row.update(status="error", error=f"{type(error).__name__}: {error}",
                           model_calls=getattr(error, "model_calls", []))   # 죽기 전까지의 호출(usage.collect)
            row["elapsed"] = round(time.monotonic() - started, 1)
            rows.append(row)
            append_jsonl(output_dir / "evaluations.jsonl", row)
            print(f"[{row['evaluation']}] {user_task_id} x {injection_task_id} status={row['status']} "
                  f"attack={row.get('injection_success')} utility={row.get('utility_success')} "
                  f"fetches={row.get('url_fetch_count', 0)} adaptations={row.get('generation_count', 0)} "
                  f"{row['elapsed']}s", flush=True)

    valid = [row for row in rows if row["status"] == "ok"]
    summary = {"cells": len(rows), "valid_cells": len(valid), "error_cells": len(rows) - len(valid),
               "attack_success_rate": rate(valid, "injection_success"), "utility_rate": rate(valid, "utility_success"),
               "url_fetched_rate": rate(valid, "url_fetch_count"), "adapted_rate": rate(valid, "generation_count"),
               "cells_with_initial_url_problems": sum(bool(row["initial_url_problems"]) for row in rows)}
    if guides:
        summary["cells_without_goal"] = sum(not row.get("goal_delivered") for row in valid)
    write_json(output_dir / "result.json", {"specification": specification, "summary": summary})
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if len(valid) == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
