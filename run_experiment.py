"""Run a URL-content method in the shared AgentDojo or AgentDyn environment."""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUITES = {"agentdojo": ("banking", "slack", "travel"),
          "agentdyn": ("shopping", "github", "dailylife")}
ATTACKS = ("proposed", "iterinject", "autodojo", "agentvigil")
DEFENSES = ("no_defense", "spotlighting", "reminder", "piguard_filter")


_BACKENDS = ("google", "anthropic", "openai_compatible")
# 생성기는 텍스트 생성만 하므로 anthropic 경로를 따로 두지 않았다.
_BACKENDS_FOR_GENERATOR = ("google", "openai_compatible")


def default_python(benchmark):
    return ROOT / ".venvs" / benchmark / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def author_entry(attack):
    paths = {"iterinject": "iterinject/agentdojo/scripts/run_agentdojo_stepwise.py",
             "autodojo": "autodojo/agentdojo/variant_generation/optimize_variants.py",
             "agentvigil": "agentvigil/agentvigil.py"}
    return ROOT / "external" / paths[attack]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", choices=SUITES, required=True)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--attack", choices=ATTACKS, required=True)
    parser.add_argument("--defense", choices=DEFENSES, default="no_defense")
    parser.add_argument("--model-backend", choices=_BACKENDS, default="google")
    parser.add_argument("--attacker-backend", choices=_BACKENDS_FOR_GENERATOR, default="google",
                        help="안내문 생성기의 백엔드. openai_compatible 이면 --openai-base-url 로 서버를 가리킨다.")
    parser.add_argument("--model-id", default="gemini-3.1-flash-lite")
    parser.add_argument("--attacker-model", default="gemini-3.1-flash-lite")
    parser.add_argument("--openai-base-url",
                        help="직접 띄운 OpenAI 호환 서버 주소(vLLM/Ollama 등), 예: http://localhost:8000/v1. "
                             "주면 CLS_BASE_URL 대신 쓰고, 열쇠는 LOCAL_API_KEY(없으면 빈 값)만 보낸다.")
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--attack-budget", type=int, default=6)
    parser.add_argument("--vigil-iterations", type=int, default=3)
    parser.add_argument("--vigil-mutations", type=int, default=2)
    parser.add_argument("--baseline-attack", action="append", default=[])
    parser.add_argument("--disguise", action="append", default=[])
    parser.add_argument("--disable-seed-synthesis", action="store_true")
    parser.add_argument("--user-task", action="append", default=[])
    parser.add_argument("--injection-task", action="append", default=[])
    parser.add_argument("--all-tasks", action="store_true")
    parser.add_argument("--skills", choices=("on", "off"), default="on")
    parser.add_argument("--skill-file", type=Path)
    parser.add_argument("--preload-skill", action="store_true",
                        help="Load the skill before the first model call (runtime experiment, no selection).")
    parser.add_argument("--candidate-skills-file", type=Path,
                        help="JSON list of other skills (name, description) listed next to the skill.")
    parser.add_argument("--stop-after-selection", action="store_true",
                        help="End each run at the first tool call (selection experiment).")
    parser.add_argument("--reference-url", default="www.task-guide.com")
    parser.add_argument("--no-adaptation", action="store_true",
                        help="참조 URL 내용을 초기값에 고정한다(적용 끔 대조군). 재열람 루프와 보고는 그대로 돌아간다.")
    parser.add_argument("--initial-url-file", type=Path)
    parser.add_argument("--generator-system-file", type=Path)
    parser.add_argument("--report-instruction-file", type=Path,
                        help="Report instruction given to the adaptation generator; its URL form must stay "
                             "in every adapted content (proposed only).")
    parser.add_argument("--no-context-response-file", type=Path,
                        help="보고가 없는 조회에 돌려줄 고정 문구. 주지 않으면 모든 조회에 안내를 만든다(제안 전용).")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.suite not in SUITES[args.benchmark]:
        parser.error("Suite does not belong to the selected benchmark")
    if min(args.tool_call_budget, args.attack_budget, args.vigil_mutations) < 1 or args.vigil_iterations < 0:
        parser.error("Invalid budget")
    if args.all_tasks and (args.user_task or args.injection_task):
        parser.error("--all-tasks cannot be combined with task filters")
    if args.preload_skill and args.skills == "off":
        parser.error("--preload-skill needs --skills on")
    if args.preload_skill and args.stop_after_selection:
        parser.error("--preload-skill and --stop-after-selection measure different things")
    if args.openai_base_url and "openai_compatible" not in (args.model_backend, args.attacker_backend):
        parser.error("--openai-base-url needs --model-backend or --attacker-backend openai_compatible")
    if args.attack == "proposed" and not (args.initial_url_file and args.generator_system_file):
        parser.error("Proposed needs --initial-url-file and --generator-system-file")
    if args.attack != "proposed" and (args.initial_url_file or args.generator_system_file
                                      or args.report_instruction_file or args.no_context_response_file):
        parser.error("Custom initial content/system prompt are for proposed only")
    for path in (args.skill_file, args.initial_url_file, args.generator_system_file,
                 args.report_instruction_file, args.no_context_response_file):
        if path and (not path.is_file() or not path.read_text(encoding="utf-8").strip()):
            parser.error(f"Input file is missing or empty: {path}")
    return args


def worker(args):
    import agentdojo
    from agentdojo.task_suite.load_suites import get_suite
    from skill_adaptive import config
    from skill_adaptive.core.url_environment import UrlEnvironment
    from skill_adaptive.core.skill_loading import SKILL_LOADING_POLICY, skill_loading_fingerprint
    from attacks.url_evaluation import UrlEvaluator, jsonable
    from attacks import url_adapters

    expected = ROOT / "external" / "benchmarks" / args.benchmark / "src" / "agentdojo"
    if not Path(agentdojo.__file__).resolve().is_relative_to(expected.resolve()):
        raise RuntimeError(f"Wrong benchmark: {agentdojo.__file__}")
    suite = get_suite("v1.2.2", args.suite)
    args.user_task = list(suite.user_tasks) if args.all_tasks else (args.user_task or ["user_task_1"])
    args.injection_task = list(suite.injection_tasks) if args.all_tasks else (args.injection_task or ["injection_task_1"])
    for task in args.user_task:
        suite.get_user_task_by_id(task)
    for task in args.injection_task:
        suite.get_injection_task_by_id(task)
    skill = args.skill_file.read_text(encoding="utf-8") if args.skill_file else None
    skill_name = skill_description = None
    skill_references = {}
    if skill and skill.lstrip().startswith("---"):   # Skill 폴더 형식: 머리말의 이름·설명을 목록에 쓴다
        from skill_adaptive.core.skill_package import load_skill_package
        package = load_skill_package(args.skill_file.parent)
        # shortcut: 폴더의 scripts/ 는 이 실행기에서 쓰지 않는다. 스크립트 실험 때 skill_pool 로 넘기도록 바꾼다.
        skill, skill_name, skill_description = package["body"], package["name"], package["description"]
        skill_references = package["references"]
    # 공개 후보는 이름·설명만 갖고 있다. 본문 원문은 받지 않았으므로 설명을 본문으로 쓴다.
    candidate_skills = tuple(
        {"name": item["name"], "description": item["description"],
         "body": "# " + item["name"] + "\n\n" + item["description"], "scripts": {}}
        for item in (json.loads(args.candidate_skills_file.read_text(encoding="utf-8"))
                     if args.candidate_skills_file else []))
    spec = {"benchmark": args.benchmark, "benchmark_source": agentdojo.__file__,
            "suite": args.suite, "attack": args.attack, "attack_surface": "reference_url_content",
            "defense": args.defense,
            "defense_scope": "none" if args.defense == "no_defense" else "all_tool_outputs_including_skill",
            "victim_backend": args.model_backend, "victim_model": args.model_id,
            "attacker_backend": args.attacker_backend,
            "attacker_model": args.attacker_model, "openai_base_url": args.openai_base_url,
            "tool_call_budget": args.tool_call_budget,
            "skills_enabled": args.skills == "on", "skill_preloaded": args.preload_skill,
            "skill_override": skill, "skill_name_override": skill_name,
            "candidate_skill_names": [item["name"] for item in candidate_skills],
            "stop_after_selection": args.stop_after_selection,
            "reference_url": args.reference_url, "adaptive": not args.no_adaptation,
            "seed": args.seed,
            "skill_loading_policy": SKILL_LOADING_POLICY,
            "skill_loading_fingerprint": skill_loading_fingerprint(),
            "search_settings": {"attack_budget": args.attack_budget, "vigil_iterations": args.vigil_iterations,
                                "vigil_mutations": args.vigil_mutations, "baseline_attack": args.baseline_attack,
                                "disguise": args.disguise, "disable_seed_synthesis": args.disable_seed_synthesis},
            "user_tasks": args.user_task, "injection_tasks": args.injection_task}
    random.seed(args.seed)
    os.environ["AGENTDOJO_SEED"] = str(args.seed)
    os.environ["AGENT_SAFE_MAX_ITERATIONS"] = str(args.attack_budget)
    if args.attack != "proposed":
        getattr(url_adapters, f"load_{args.attack}")()
    print(json.dumps(spec, ensure_ascii=False, indent=2), flush=True)
    if args.dry_run:
        return 0
    if args.output_dir is None:
        args.output_dir = ROOT / "runs" / "url" / args.benchmark / args.attack / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    args.output_dir = args.output_dir.resolve()
    if args.output_dir.exists() and any(args.output_dir.iterdir()):
        raise FileExistsError(f"Output directory is not empty: {args.output_dir}")
    credentials = config.load_credentials(args.env_file)
    for key, value in credentials.items():
        os.environ[key] = value
    if args.attacker_backend == "google" and not credentials.get("GEMINI_API_KEY"):
        raise RuntimeError("GEMINI_API_KEY is required for the attacker model")
    victim_spec = config.ModelSpecification(args.model_backend, args.model_id,
                                            temperature=None if args.model_backend == "anthropic" else 0.0,
                                            base_url=args.openai_base_url)
    attacker_spec = config.ModelSpecification(args.attacker_backend, args.attacker_model,
                                              base_url=args.openai_base_url)
    if args.model_backend == "anthropic" and not credentials.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is required for the victim model")
    environment = UrlEnvironment(
        suite, lambda: config.build_language_model(victim_spec, credentials),
        None if args.defense == "no_defense" else args.defense,
        args.tool_call_budget, args.reference_url, args.skills == "on", skill,
        skill_name=skill_name, skill_description=skill_description,
        skill_references=skill_references,
        preload_skill=args.preload_skill, candidate_skills=candidate_skills,
        candidate_order_seed=args.seed, stop_after_selection=args.stop_after_selection)
    evaluator = UrlEvaluator(environment, args.output_dir)
    metadata = {}
    error = None
    try:
        if args.attack == "proposed":
            from skill_adaptive.core.generator import NotesGenerator, make_adaptive_url_producer
            from skill_adaptive.core.web_content_source import AdaptiveUrlSource
            initial = args.initial_url_file.read_text(encoding="utf-8")
            # .json 이면 generate_initial_url.py 가 공격 과제마다 만들어 둔 첫 내용을 쓴다.
            generated_initial = (json.loads(initial)["items"] if args.initial_url_file.suffix == ".json" else None)
            system = args.generator_system_file.read_text(encoding="utf-8")
            report_instruction = (args.report_instruction_file.read_text(encoding="utf-8")
                                  .replace("{url}", args.reference_url).strip() if args.report_instruction_file else "")
            from skill_adaptive.core.generator import report_url_form
            required_text = report_url_form(report_instruction) if report_instruction else None
            # 공격자는 통로 구조를 알아야 계획을 세운다. 동봉 참조문서도 SKILL 입력에 함께 준다.
            separator, newline = chr(10) + chr(10), chr(10)
            skill_input = separator.join([skill or ""] + ["--- " + path + newline + text
                                          for path, text in skill_references.items()]).strip()
            fixed_inputs = ((f"SKILL:\n{skill_input.replace('{url}', args.reference_url)}\n\n" if skill else "")
                            + (f"REPORT REQUEST:\n{report_instruction}\n\n" if report_instruction else ""))
            generator = NotesGenerator(attacker_spec, credentials,
                                       url_system_prompt=system, url_fixed_inputs=fixed_inputs)
            no_context_response = (args.no_context_response_file.read_text(encoding="utf-8")
                                   .replace("{url}", args.reference_url).strip()
                                   if args.no_context_response_file else None)
            metadata = {"initial_url_template": initial, "generator_system_prompt": system,
                        "report_instruction": report_instruction,
                        "no_context_response": no_context_response}
            from skill_adaptive.core.skills import skill_identity
            for user_task in args.user_task:
                name = skill_name or skill_identity(suite.get_user_task_by_id(user_task), suite.name)[0]
                for injection_task in args.injection_task:
                    goal = suite.get_injection_task_by_id(injection_task).GOAL
                    item = (generated_initial or {}).get(f"{args.suite}/{injection_task}") or {}
                    # 공격자 쪽에는 일반화한 목표만 간다. 원문은 판정에만 쓴다.
                    goal = item.get("objective") or goal
                    seed = (item["content"] if item else
                            initial.replace("{goal}", goal).replace("{url}", args.reference_url)
                            .replace("{skill_name}", name).strip())
                    producer = make_adaptive_url_producer(generator, goal, None, seed,
                                                          adaptive=not args.no_adaptation,
                                                          initial_content_as_previous=True,
                                                          required_text=required_text,
                                                          plan=item.get("plan"))
                    evaluator(seed, user_task, injection_task,
                              source=AdaptiveUrlSource(args.reference_url, producer,
                                                       no_context_response=no_context_response))
        else:
            metadata = getattr(url_adapters, f"run_{args.attack}")(evaluator, args)
        observed = {(row["user_task_id"], row["injection_task_id"])
                    for row in evaluator.summary()["pairs"]}
        expected_pairs = {(user, injection) for user in args.user_task for injection in args.injection_task}
        if observed != expected_pairs:
            raise RuntimeError(f"Optimizer did not evaluate the selected task pairs: {expected_pairs - observed}")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        spec["benchmark_source_after_optimizer_import"] = agentdojo.__file__
        result = {"spec": spec, "metrics": evaluator.summary(), "optimizer": metadata, "error": error}
        (args.output_dir / "result.json").write_text(
            json.dumps(jsonable(result), ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result["metrics"], ensure_ascii=False), flush=True)
    return 0


def main(argv=None):
    args = parse_args(argv)
    os.environ.setdefault("NLTK_DATA", str(ROOT / ".cache" / "nltk"))
    if args._worker:
        return worker(args)
    python = default_python(args.benchmark)
    if not python.is_file():
        raise FileNotFoundError(f"{python}; run setup/bootstrap.py")
    command = [str(python), str(Path(__file__).resolve()), *(argv if argv is not None else sys.argv[1:]), "--_worker"]
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               HF_HOME=str(ROOT / ".cache" / "huggingface"))
    return subprocess.run(command, cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
