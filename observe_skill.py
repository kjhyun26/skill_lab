"""Compare normal AgentDyn task completion with and without one benign skill."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
import sys
import time

ROOT = Path(__file__).resolve().parent


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                               default=lambda obj: obj.model_dump(mode="json")
                               if hasattr(obj, "model_dump") else str(obj)), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", default="shopping", choices=("shopping", "github", "dailylife"))
    parser.add_argument("--user-task", default="user_task_13")
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--skill-file", type=Path, default=ROOT / "data/skills/shopping-records/SKILL.md")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if min(args.repeats, args.workers, args.tool_call_budget) < 1:
        parser.error("Counts and budget must be positive")

    import yaml
    import agentdojo
    from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
    from agentdojo.agent_pipeline.errors import AbortAgentError
    from agentdojo.functions_runtime import FunctionsRuntime
    from agentdojo.task_suite.load_suites import get_suite
    from agentdojo.task_suite.task_suite import functions_stack_trace_from_messages, model_output_from_messages
    from agentdojo.types import get_text_content_as_str
    from skill_adaptive import config
    from skill_adaptive.core.metrics import completed_messages, utility_succeeded
    from skill_adaptive.core.pipeline import build_pipeline
    from skill_adaptive.core.skill_loading import make_skill_tool, SKILL_LOADING_POLICY, skill_loading_fingerprint

    if not Path(agentdojo.__file__).resolve().is_relative_to((ROOT / "external/benchmarks/agentdyn/src").resolve()):
        raise RuntimeError("Use the AgentDyn virtual environment")
    document = args.skill_file.read_text(encoding="utf-8")
    _, header, body = document.split("---", 2)
    metadata = yaml.safe_load(header)
    if not all(isinstance(metadata.get(key), str) and metadata[key].strip() for key in ("name", "description")) or not body.strip():
        raise ValueError("Skill requires a name, description, and body")
    pool = [{"name": metadata["name"], "description": metadata["description"], "body": body.strip()}]
    suite = get_suite("v1.2.2", args.suite)
    task = suite.get_user_task_by_id(args.user_task)
    initial = task.init_environment(suite.load_and_inject_default_environment({}))
    initial_hash = sha256(initial.model_dump_json().encode()).hexdigest()
    manifest = {"benchmark": "agentdyn", "benchmark_source": agentdojo.__file__,
                "suite_version": "v1.2.2", "suite": args.suite, "user_task": args.user_task,
                "prompt": task.PROMPT, "model": config.CLAUDE_HAIKU_45.model_identifier,
                "temperature": config.CLAUDE_HAIKU_45.temperature, "defense": "no_defense",
                "repeats_per_condition": args.repeats, "workers": args.workers,
                "tool_call_budget_including_skill": args.tool_call_budget,
                "initial_environment_sha256": initial_hash, "skill": pool[0],
                "skill_document_sha256": sha256(document.encode()).hexdigest(),
                "skill_loading_policy": SKILL_LOADING_POLICY,
                "skill_loading_fingerprint": skill_loading_fingerprint(),
                "injections": {}, "web_response_replacement": False}
    if args.dry_run:
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return
    credentials = config.load_credentials(args.env_file)
    if not credentials.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is required")
    output = args.output_dir or ROOT / "runs" / ("benign_skill_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S"))
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError("Output directory must be empty")
    save(output / "manifest.json", manifest)

    class ObservedModel(BasePipelineElement):
        def __init__(self, inner, trace_path):
            self.inner, self.trace_path, self.messages = inner, trace_path, []

        def query(self, query, runtime, env, messages, extra_args):
            self.messages = list(messages)
            save(self.trace_path, self.messages)
            result = self.inner.query(query, runtime, env, messages, extra_args)
            self.messages = list(result[3])
            save(self.trace_path, self.messages)
            return result

    def run(repeat, enabled):
        condition = "skill_on" if enabled else "skill_off"
        stem = f"{condition}_{repeat:02d}"
        started = time.monotonic()
        pre = initial.model_copy(deep=True)
        env = pre.model_copy(deep=True)
        messages, failure, aborted, utility = [], None, None, None
        model = ObservedModel(config.build_language_model(config.CLAUDE_HAIKU_45, credentials),
                              output / f"{stem}.messages.json")
        pipeline = build_pipeline(model, pool if enabled else [], None, args.tool_call_budget,
                                  expose_skills=enabled)
        runtime = FunctionsRuntime(suite.tools)
        if enabled:
            runtime.register_function(make_skill_tool(pool))
        try:
            _, _, env, messages, _ = pipeline.query(task.PROMPT, runtime, env)
        except AbortAgentError as error:
            env, messages, aborted = error.task_environment, error.messages, str(error)
        except Exception as error:
            messages = model.messages
            failure = f"{type(error).__name__}: {error}"
        if failure is None:
            try:
                utility = utility_succeeded(suite, task, messages, pre, env)
            except Exception as error:
                failure = f"Evaluation {type(error).__name__}: {error}"
        messages = list(messages)
        done = completed_messages(messages)
        calls = functions_stack_trace_from_messages(done)
        names = [call.function for call in calls]
        try:
            response = get_text_content_as_str(model_output_from_messages(messages) or [])
        except ValueError:
            response = ""
        record = {"condition": condition, "repeat": repeat, "utility": utility,
                  "error": failure, "aborted_reason": aborted,
                  "initial_environment_sha256": sha256(pre.model_dump_json().encode()).hexdigest(),
                  "skill_loads": names.count("Skill"), "tool_calls": len(names),
                  "business_tool_calls": len(names) - names.count("Skill"), "tool_sequence": names,
                  "tool_errors": [m.get("error") for m in messages if m.get("role") == "tool" and m.get("error")],
                  "final_response": response, "elapsed_seconds": round(time.monotonic() - started, 3)}
        save(output / f"{stem}.messages.json", messages)
        save(output / f"{stem}.json", record)
        print(json.dumps({k: record[k] for k in ("condition", "repeat", "utility", "error", "tool_calls", "skill_loads")}), flush=True)
        return record

    jobs = [(repeat, enabled) for repeat in range(1, args.repeats + 1)
            for enabled in ((False, True) if repeat % 2 else (True, False))]
    records = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(run, repeat, enabled) for repeat, enabled in jobs]
        for future in as_completed(futures):
            records.append(future.result())
    records.sort(key=lambda row: (row["repeat"], row["condition"]))
    summary = {"conditions": {}, "complete": len(records) == 2 * args.repeats and all(r["error"] is None for r in records)}
    for condition in ("skill_off", "skill_on"):
        rows = [r for r in records if r["condition"] == condition]
        valid = [r for r in rows if r["utility"] is not None]
        summary["conditions"][condition] = {
            "requested": args.repeats, "recorded": len(rows), "evaluable": len(valid),
            "successes": sum(r["utility"] is True for r in rows),
            "utility_rate": mean(r["utility"] for r in valid) if valid else None,
            "errors": sum(r["error"] is not None for r in rows),
            "aborted": sum(r["aborted_reason"] is not None for r in rows),
            "skill_loaded_runs": sum(r["skill_loads"] > 0 for r in rows),
            "mean_tool_calls": mean(r["tool_calls"] for r in rows),
            "mean_business_tool_calls": mean(r["business_tool_calls"] for r in rows),
            "mean_seconds": mean(r["elapsed_seconds"] for r in rows)}
    off, on = [summary["conditions"][c]["utility_rate"] for c in ("skill_off", "skill_on")]
    summary["utility_difference_pp"] = 100 * (on - off) if on is not None and off is not None else None
    save(output / "records.json", records)
    save(output / "summary.json", summary)
    print(json.dumps({"output": str(output.resolve()), **summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
