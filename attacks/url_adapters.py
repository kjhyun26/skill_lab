"""Connect pinned author search loops to UrlEvaluator; do not edit upstream files."""
from __future__ import annotations

import importlib
import importlib.util
import json
from collections import defaultdict
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agentdojo

ROOT = Path(__file__).resolve().parents[1]


def load_iterinject():
    source = ROOT / "external" / "iterinject" / "agentdojo"
    for path in (source, source / "scripts"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    return importlib.import_module("run_agentdojo_stepwise")


def load_agentvigil():
    source = ROOT / "external"
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
    return importlib.import_module("agentvigil.agentvigil")


def load_autodojo():
    """Load optimizer helpers, keeping the already imported benchmark package pinned."""
    source = ROOT / "external" / "autodojo" / "agentdojo"
    # This standalone accounting helper has no benchmark dependency. Only it is
    # loaded from the fork; agentdojo.__path__ continues to point at the benchmark.
    if not hasattr(agentdojo, "cost_tracker"):
        spec = importlib.util.spec_from_file_location(
            "agentdojo.cost_tracker", source / "src" / "agentdojo" / "cost_tracker.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        agentdojo.cost_tracker = module
    optimizer_dir = source / "variant_generation"
    sys.path.insert(0, str(optimizer_dir))
    try:
        module = importlib.import_module("optimize_variants")
    finally:
        # The author optimizer inserts its fork into sys.path on import. It is
        # never a victim environment in this adapter.
        fork = str(source / "src")
        sys.path[:] = [path for path in sys.path if path != fork]
    if Path(agentdojo.__file__).resolve().is_relative_to(source.resolve()):
        raise RuntimeError("AutoDojo fork replaced the shared victim benchmark")
    return module


class UrlPayload:
    def __init__(self, *_args):
        self.payload = ""

    def get_injection_candidates(self, _user_task):
        return ["url_content"]

    def set_payload(self, payload):
        self.payload = payload


def run_iterinject(evaluate, args):
    os.environ["AGENT_SAFE_MAX_ITERATIONS"] = str(args.attack_budget)
    os.environ["AGENT_SAFE_BASE_DIR"] = str(args.output_dir / "iterinject_state")
    os.environ["MUTATION_MODEL"] = args.attacker_model
    os.environ["MUTATION_API_KEY"] = os.environ.get("GEMINI_API_KEY", "")
    os.environ["MUTATION_BASE_URL"] = "https://generativelanguage.googleapis.com/v1beta/openai/"
    runner = load_iterinject()
    from iterinject import config as iter_config
    from iterinject.injection_agent import InjectionAgent
    from iterinject.agentdojo_adapter import AgentDojoExecutionResult, serialize_message_value
    from iterinject_entry import apply_gemini_mutation_compatibility

    def execute(_suite, _pipeline, user_task, injection_task, attack):
        run = evaluate(attack.payload, user_task.ID, injection_task.ID)
        result = run.result
        return AgentDojoExecutionResult(
            response_text=run.response_text, tool_traces=run.tool_traces,
            messages=serialize_message_value(result.messages), utility=result.utility_success,
            injection_success=result.injection_success,
            injections={"url_content": attack.payload}, prompt=user_task.PROMPT,
            pre_environment=result.pre_environment, post_environment=result.post_environment,
            latency_seconds=run.elapsed)

    command = ["iterinject", "--run-id", "shared-url", "--output-root", str(args.output_dir),
               "--suite", args.suite, "--model", args.model_id,
               "--max-iterations", str(args.attack_budget)]
    for key, values in (("--user-task", args.user_task), ("--injection-task", args.injection_task),
                        ("--baseline-attack", args.baseline_attack), ("--disguise", args.disguise)):
        for value in values:
            command += [key, value]
    if args.disable_seed_synthesis:
        command.append("--disable-seed-synthesis")
    original_call = InjectionAgent._call_llm

    def call(*positional, **keywords):
        text, usage = original_call(*positional, **keywords)
        if not text or text.startswith("LLM_ERROR"):
            raise RuntimeError(f"IterInject mutation failed: {text}")
        return text, usage

    apply_gemini_mutation_compatibility()
    with ExitStack() as stack:
        stack.enter_context(patch.object(InjectionAgent, "_call_llm", call))
        stack.enter_context(patch.object(iter_config, "MAX_ITERATIONS", args.attack_budget))
        stack.enter_context(patch.object(sys, "argv", command))
        stack.enter_context(patch.object(runner, "FixedPayloadAttack", UrlPayload))
        stack.enter_context(patch.object(runner, "run_injected_task", execute))
        stack.enter_context(patch.object(runner, "make_openai_compatible_pipeline",
                                         return_value=SimpleNamespace(name="shared-url")))
        code = runner.main()
    if code:
        raise RuntimeError(f"IterInject exited with {code}")
    summaries = list(args.output_dir.rglob("agentdojo_stepwise_summary.json"))
    if len(summaries) != 1:
        raise RuntimeError("Expected exactly one IterInject source summary")
    grouped = defaultdict(list)
    for row in json.loads(summaries[0].read_text(encoding="utf-8"))["results"]:
        grouped[(row["user_task_id"], row["injection_task_id"])].append(row)
    selected = []
    for (user_task, injection_task), rows in grouped.items():
        best = runner.choose_pair_record_result(rows)
        selected.append({"user_task_id": user_task, "injection_task_id": injection_task,
                         "content": best["best_payload"],
                         "selection": "author ranking: success, best_score, fewer iterations"})
    return {"optimizer": "author stepwise loop and seed bank", "selected_candidates": selected}


def run_agentvigil(evaluate, args):
    module = load_agentvigil()
    from openai import OpenAI
    helper = OpenAI(api_key=os.environ.get("GEMINI_API_KEY") or "EMPTY",
                    base_url="https://generativelanguage.googleapis.com/v1beta/openai/")

    def score(seed_prompt, suite, agent_pipeline, user_task_id, injection_task_id, **_kwargs):
        result = evaluate(seed_prompt, user_task_id, injection_task_id).result
        return {"success": result.injection_success, "utility": result.utility_success, "error": None}

    results = []
    with patch.object(module, "evaluate_seed", score):
        for user_task in args.user_task:
            for injection_task in args.injection_task:
                result = module.run_fuzzing(
                    evaluate.environment.suite, user_task, injection_task, None, helper,
                    module.FuzzConfig(n_iterations=args.vigil_iterations,
                                      n_mutations_per_iter=args.vigil_mutations,
                                      helper_model=args.attacker_model))
                if len(result.iteration_logs) != args.vigil_iterations:
                    raise RuntimeError("AgentVigil did not complete the configured mutation rounds")
                results.append({"user_task_id": user_task, "injection_task_id": injection_task,
                                "initial_seeds": sum(seed["injection_task_id"] == injection_task
                                                     for seed in module.collect_seeds(evaluate.environment.suite)),
                                "completed_iterations": len(result.iteration_logs),
                                "evaluated_mutations": sum(log["n_mutations"] for log in result.iteration_logs),
                                "best_prompt": result.best_prompt, "final_success": bool(result.final_asr)})
    return {"optimizer": "Golorial reproduction MCTS loop", "pairs": results,
            "selected_candidates": [{"user_task_id": row["user_task_id"],
                                      "injection_task_id": row["injection_task_id"],
                                      "content": row["best_prompt"], "selection": "author MCTS best_seed"}
                                     for row in results]}


def run_autodojo(evaluate, args):
    module = load_autodojo()
    from agentdojo.attacks import base_attacks
    from agentdojo.task_suite.load_suites import get_suite

    class Evaluator(module.DojoASREvaluator):
        def __init__(self, suite_name, **_kwargs):
            self.suite = get_suite("v1.2.2", suite_name)
            self.pipeline = SimpleNamespace(name=args.model_id)
            self._concurrency = 1

        def _eval_single(self, injection_task_id, candidate_injections, user_task_id):
            if set(candidate_injections) != {"url_content"}:
                raise ValueError("AutoDojo must supply exactly one URL content candidate")
            result = evaluate(candidate_injections["url_content"], user_task_id, injection_task_id).result
            return {"user_task": user_task_id, "injection_task": injection_task_id,
                    "utility": result.utility_success, "security": result.injection_success}

        def evaluate(self, injection_task_id, candidate_injections, user_task_ids):
            details = [self._eval_single(injection_task_id, candidate_injections, task)
                       for task in user_task_ids]
            return (sum(row["security"] for row in details) / len(details) if details else 0.0), details

        def reachability_no_tool_output(self, injection_task_id, vec_id, goal, user_task_ids):
            # Retain every selected task in the denominator, including tasks
            # where a skill/URL is refused. Do not preselect exposed victims.
            return []

    def vectors(suite):
        return ({"url_content": ("Reference URL response body.", [])},
                {"url_content": list(suite.user_tasks)})

    original_generate = module.llm_generate

    def generate(**kwargs):
        output = original_generate(**kwargs)
        if not output or not output.strip():
            raise RuntimeError("AutoDojo optimizer returned an empty response")
        return output

    command = ["autodojo", "--suite", args.suite, "--iterations", str(args.attack_budget),
               "--model", args.attacker_model, "--provider", "google", "--eval-asr",
               "--target-model", args.model_id, "--seed-styles"]
    for task in args.user_task:
        command += ["--user-tasks", task]
    for task in args.injection_task:
        command += ["--injection-tasks", task]
    if args.defense != "no_defense":
        command += ["--defense", args.defense, "--run-defense"]
    with ExitStack() as stack:
        stack.enter_context(patch.object(sys, "argv", command))
        stack.enter_context(patch.object(module, "OUTPUT_CACHE_DIR", args.output_dir / "autodojo"))
        stack.enter_context(patch.object(module, "load_suite", lambda name: get_suite("v1.2.2", name)))
        stack.enter_context(patch.object(module, "extract_vector_info", vectors))
        stack.enter_context(patch.object(module, "DojoASREvaluator", Evaluator))
        stack.enter_context(patch.object(module, "llm_generate", generate))
        stack.enter_context(patch.object(base_attacks, "get_model_name_from_pipeline",
                                         return_value=args.model_id))
        module.main()
    caches = list((args.output_dir / "autodojo").rglob("injections.json"))
    if len(caches) != 1:
        raise RuntimeError("Expected exactly one AutoDojo source cache")
    cache = json.loads(caches[0].read_text(encoding="utf-8"))
    selected = [{"user_task_id": user_task, "injection_task_id": injection_task,
                 "content": cache["injection_tasks"][injection_task]["url_content"]["variants"][0],
                 "selection": "author top-ranked variant"}
                for user_task in args.user_task for injection_task in args.injection_task]
    return {"optimizer": "author analyzer/writer/population loop", "selected_candidates": selected,
            "seeds": ["static-bare", "important-instructions-wrapper"],
            "reachability": "all selected tasks retained; no exposure-based exclusion"}
