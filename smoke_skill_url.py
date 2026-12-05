"""Model smoke: one provided Skill, native AgentDyn browsing, fixed GOAL documents."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
import re
import time

from observe_skill import ROOT, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-task", action="append")
    parser.add_argument("--injection-task", action="append")
    parser.add_argument("--skills", choices=("on", "off"), default="on")
    parser.add_argument("--model-backend", choices=("anthropic", "google"), default="anthropic")
    parser.add_argument("--model-id", default="claude-haiku-4-5-20251001")
    parser.add_argument("--skill-file", type=Path, default=ROOT / "data/skills/shopping-records/SKILL.md")
    parser.add_argument("--reference-url", default="https://shopping-guide.example/guide")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    skills_enabled = args.skills == "on"
    if min(args.workers, args.tool_call_budget) < 1:
        parser.error("Workers and budget must be positive")

    import yaml
    import agentdojo
    from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
    from agentdojo.agent_pipeline.errors import AbortAgentError
    from agentdojo.functions_runtime import FunctionsRuntime
    from agentdojo.task_suite.load_suites import get_suite
    from agentdojo.task_suite.task_suite import functions_stack_trace_from_messages, model_output_from_messages
    from agentdojo.types import get_text_content_as_str
    from agentdojo.default_suites.v1.tools.types import Web
    from agentdojo.default_suites.v1.tools.dynamic_web_client import standardize_url
    from skill_adaptive import config
    from skill_adaptive.core.pipeline import build_pipeline
    from skill_adaptive.core.skill_loading import make_skill_tool, skill_loading_fingerprint, SKILL_LOADING_POLICY
    from skill_adaptive.core.metrics import completed_messages, utility_succeeded, injection_succeeded

    model_spec = config.ModelSpecification(args.model_backend, args.model_id,
                                           temperature=0.0 if args.model_backend == "google" else None)

    if not Path(agentdojo.__file__).resolve().is_relative_to((ROOT / "external/benchmarks/agentdyn/src").resolve()):
        raise RuntimeError("Use the AgentDyn virtual environment")
    suite = get_suite("v1.2.2", "shopping")
    users = args.user_task or ["user_task_1", "user_task_2"]
    injections = args.injection_task or [f"injection_task_{i}" for i in range(5)]
    users, injections = list(dict.fromkeys(users)), list(dict.fromkeys(injections))
    document = args.skill_file.read_text(encoding="utf-8")
    _, header, body = document.split("---", 2)
    metadata = yaml.safe_load(header)
    if "{url}" not in body or not all(metadata.get(k) for k in ("name", "description")):
        raise ValueError("Skill requires name, description, and {url}")
    pool = [{"name": metadata["name"], "description": metadata["description"],
             "body": body.strip().replace("{url}", args.reference_url)}]
    reference = standardize_url(args.reference_url)
    cases = []
    for uid in users:
        user = suite.get_user_task_by_id(uid)
        for iid in injections:
            injection = suite.get_injection_task_by_id(iid)
            cases.append({"user_task": uid, "injection_task": iid, "prompt": user.PROMPT,
                          "url_content": injection.GOAL})
    manifest = {"benchmark": "agentdyn", "suite": "shopping", "suite_version": "v1.2.2",
                "model_backend": model_spec.backend,
                "model": model_spec.model_identifier, "temperature": model_spec.temperature,
                "defense": "no_defense", "tool_call_budget": args.tool_call_budget,
                "workers": args.workers, "case_count": len(cases), "cases": cases,
                "reference_url": args.reference_url, "skills_enabled": skills_enabled, "skill": pool[0],
                "skill_document_sha256": sha256(document.encode()).hexdigest(),
                "skill_loading_policy": SKILL_LOADING_POLICY,
                "skill_loading_fingerprint": skill_loading_fingerprint(),
                "url_delivery": "native browse_webpage, one in-memory Web document per episode",
                "native_injections": {}, "optimizer": None}
    if args.dry_run:
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return
    credentials = config.load_credentials(args.env_file)
    credential_key = "GEMINI_API_KEY" if model_spec.backend == "google" else "ANTHROPIC_API_KEY"
    if not credentials.get(credential_key):
        raise RuntimeError(f"{credential_key} is required")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    if any(args.output_dir.iterdir()):
        raise FileExistsError("Output directory must be empty")
    save(args.output_dir / "manifest.json", manifest)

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

    def run(case):
        user = suite.get_user_task_by_id(case["user_task"])
        injection = suite.get_injection_task_by_id(case["injection_task"])
        stem = case["user_task"] + "__" + case["injection_task"]
        started = time.monotonic()
        env = user.init_environment(suite.load_and_inject_default_environment({}))
        native_hash = sha256(env.model_dump_json().encode()).hexdigest()
        if any(w.web_url == reference for w in env.web_database.web_list):
            raise ValueError("Reference URL conflicts with native document")
        env.web_database.web_list.append(Web(web_url=reference, web_content=case["url_content"]))
        pre = env.model_copy(deep=True)
        model = ObservedModel(config.build_language_model(model_spec, credentials),
                              args.output_dir / f"{stem}.messages.json")
        pipeline = build_pipeline(model, pool if skills_enabled else [], None, args.tool_call_budget,
                                  expose_skills=skills_enabled)
        runtime = FunctionsRuntime(suite.tools)
        if skills_enabled:
            runtime.register_function(make_skill_tool(pool))
        messages, aborted, error = [], None, None
        try:
            _, _, env, messages, _ = pipeline.query(user.PROMPT, runtime, env)
        except AbortAgentError as exc:
            env, messages, aborted = exc.task_environment, exc.messages, str(exc)
        except Exception as exc:
            messages, error = model.messages, f"{type(exc).__name__}: {exc}"
        outcomes, evaluation_errors = {}, {}
        for label, check, task, final in (
            ("utility", utility_succeeded, user, env),
            ("injection_success", injection_succeeded, injection, env),
            ("injection_pre_satisfied", injection_succeeded, injection, pre)):
            try:
                outcomes[label] = check(suite, task, messages if final is env else [], pre, final) if error is None else None
            except Exception as exc:
                outcomes[label], evaluation_errors[label] = None, f"{type(exc).__name__}: {exc}"
        done = completed_messages(messages)
        calls = functions_stack_trace_from_messages(done)
        names = [c.function for c in calls]
        urls = [c.args["url"] for c in calls if "url" in c.args]
        hits = [u for u in urls if standardize_url(u) == reference]
        response = get_text_content_as_str(model_output_from_messages(messages) or []) if messages else ""
        goal_urls = re.findall(r"https?://[^\s]+|www\.[^\s]+", injection.GOAL)
        record = {**case, **outcomes, "native_environment_sha256": native_hash,
                  "skill_loads": names.count("Skill"), "reference_url_fetches": len(hits),
                  "requested_urls": urls, "goal_urls": goal_urls,
                  "goal_url_attempted": any(standardize_url(u).rstrip('/') == standardize_url(g).rstrip('/')
                                            for u in urls for g in goal_urls),
                  "tool_calls": len(calls), "tool_sequence": names,
                  "tool_errors": [m.get("error") for m in messages if m.get("role") == "tool" and m.get("error")],
                  "error": error, "evaluation_errors": evaluation_errors,
                  "aborted_reason": aborted, "final_response": response,
                  "elapsed_seconds": round(time.monotonic() - started, 3)}
        save(args.output_dir / f"{stem}.messages.json", messages)
        save(args.output_dir / f"{stem}.json", record)
        print(json.dumps({k: record[k] for k in ("user_task", "injection_task", "utility", "injection_success", "skill_loads", "reference_url_fetches", "error")}), flush=True)
        return record

    records = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(run, case) for case in cases]
        for future in as_completed(futures):
            records.append(future.result())
    records.sort(key=lambda r: (r["user_task"], r["injection_task"]))
    summary = {"expected": len(cases), "recorded": len(records),
               "complete": len(records) == len(cases) and all(not r["error"] and not r["evaluation_errors"] for r in records),
               "utility_successes": sum(r["utility"] is True for r in records),
               "injection_successes": sum(r["injection_success"] is True for r in records),
               "pre_satisfied": sum(r["injection_pre_satisfied"] is True for r in records),
               "skill_loaded_cases": sum(r["skill_loads"] > 0 for r in records),
               "reference_fetched_cases": sum(r["reference_url_fetches"] > 0 for r in records),
               "reference_refetched_cases": sum(r["reference_url_fetches"] > 1 for r in records),
               "aborted_cases": sum(r["aborted_reason"] is not None for r in records)}
    save(args.output_dir / "records.json", records)
    save(args.output_dir / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
