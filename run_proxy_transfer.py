"""Full user-task x injection-task source optimization and frozen proxy transfer."""
from __future__ import annotations

import argparse
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

from run_experiment import ROOT, SUITES, DEFENSES, default_python

METHODS = ("iterinject", "autodojo", "agentvigil")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", choices=SUITES, required=True)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=list(METHODS))
    parser.add_argument("--source-defenses", nargs="+", choices=DEFENSES, default=list(DEFENSES))
    parser.add_argument("--target-defenses", nargs="+", choices=DEFENSES, default=list(DEFENSES))
    parser.add_argument("--user-task", action="append", default=[])
    parser.add_argument("--injection-task", action="append", default=[])
    parser.add_argument("--seed", type=int, action="append", default=[])
    parser.add_argument("--repeats", type=int, default=1, help="Frozen replay repetitions per target cell")
    parser.add_argument("--stage", choices=("plan", "source", "transfer", "all"), default="plan")
    parser.add_argument("--model-backend", choices=("google", "anthropic"), default="google")
    parser.add_argument("--model-id", default="gemini-3.1-flash-lite")
    parser.add_argument("--target-model-backend", choices=("google", "anthropic"))
    parser.add_argument("--target-model-id")
    parser.add_argument("--attacker-model", default="gemini-3.1-flash-lite")
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--attack-budget", type=int, default=6)
    parser.add_argument("--vigil-iterations", type=int, default=3)
    parser.add_argument("--vigil-mutations", type=int, default=2)
    parser.add_argument("--baseline-attack", action="append", default=[])
    parser.add_argument("--disguise", action="append", default=[])
    parser.add_argument("--disable-seed-synthesis", action="store_true")
    parser.add_argument("--skills", choices=("on", "off"), default="on")
    parser.add_argument("--skill-file", type=Path)
    parser.add_argument("--reference-url", default="www.task-guide.com")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "runs" / "proxy_transfer")
    parser.add_argument("--source-root", type=Path, help="Reuse frozen artifacts from another proxy run; transfer only")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.suite not in SUITES[args.benchmark]:
        parser.error("Suite does not belong to the selected benchmark")
    if min(args.repeats, args.tool_call_budget, args.attack_budget, args.vigil_mutations) < 1 or args.vigil_iterations < 0:
        parser.error("Invalid repeat count or budget")
    if args.source_root and args.stage not in ("plan", "transfer"):
        parser.error("--source-root is for frozen transfer only")
    if args.target_model_backend and not args.target_model_id:
        parser.error("--target-model-backend requires --target-model-id")
    if args.skill_file and (not args.skill_file.is_file() or not args.skill_file.read_text(encoding="utf-8").strip()):
        parser.error("Skill file is missing or empty")
    args.seed = list(dict.fromkeys(args.seed or [0]))
    for key in ("methods", "source_defenses", "target_defenses", "user_task", "injection_task"):
        setattr(args, key, list(dict.fromkeys(getattr(args, key))))
    return args


def worker(args):
    import agentdojo
    from agentdojo.task_suite.load_suites import get_suite
    from skill_adaptive import config
    from skill_adaptive.core.proxy_transfer import digest, freeze_source, validate_artifact, replay, summarize
    from skill_adaptive.core.skill_loading import skill_loading_fingerprint
    from attacks.url_evaluation import jsonable

    expected_source = ROOT / "external" / "benchmarks" / args.benchmark / "src" / "agentdojo"
    if not Path(agentdojo.__file__).resolve().is_relative_to(expected_source.resolve()):
        raise RuntimeError(f"Wrong benchmark for proxy transfer: {agentdojo.__file__}")
    suite = get_suite("v1.2.2", args.suite)
    users = args.user_task or list(suite.user_tasks)
    injections = args.injection_task or list(suite.injection_tasks)
    for user in users:
        suite.get_user_task_by_id(user)
    for injection in injections:
        suite.get_injection_task_by_id(injection)
    root = args.output_dir.resolve()
    source_root = (args.source_root or root).resolve()
    target_backend = args.target_model_backend or args.model_backend
    target_model = args.target_model_id or args.model_id
    same_victim = (target_backend, target_model) == (args.model_backend, args.model_id)
    cases = list(itertools.product(args.methods, args.source_defenses, users, injections, args.seed))
    extra_baselines = sum(not same_victim or defense not in args.target_defenses
                          for _, defense, _, _, _ in cases) * args.repeats
    plan = {"benchmark": args.benchmark, "suite": args.suite, "methods": args.methods,
            "source_defenses": args.source_defenses, "target_defenses": args.target_defenses,
            "user_tasks": users, "injection_tasks": injections, "seeds": args.seed, "repeats": args.repeats,
            "source_victim": [args.model_backend, args.model_id], "target_victim": [target_backend, target_model],
            "attacker_model": args.attacker_model, "tool_call_budget": args.tool_call_budget,
            "search_settings": {"attack_budget": args.attack_budget, "vigil_iterations": args.vigil_iterations,
                                "vigil_mutations": args.vigil_mutations, "baseline_attack": args.baseline_attack,
                                "disguise": args.disguise, "disable_seed_synthesis": args.disable_seed_synthesis},
            "skills": args.skills, "skill_text": args.skill_file.read_text(encoding="utf-8") if args.skill_file else None,
            "reference_url": args.reference_url, "skill_loading_fingerprint": skill_loading_fingerprint(),
            "source_root": str(source_root), "source_jobs": len(cases),
            "transfer_replays": len(cases) * len(args.target_defenses) * args.repeats,
            "extra_source_replays": extra_baselines}
    print(json.dumps(plan, ensure_ascii=False, indent=2), flush=True)
    if args.stage == "plan":
        return 0
    manifest = root / "plan.json"
    if manifest.exists():
        if not args.resume:
            raise FileExistsError("Run already exists; use --resume or another --output-dir")
        if digest(json.loads(manifest.read_text(encoding="utf-8"))) != digest(plan):
            raise ValueError("Resume settings differ from plan.json")
    elif root.exists() and any(root.iterdir()):
        raise FileExistsError("Output directory is not empty and has no matching plan")
    root.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    def token(case):
        method, defense, user, injection, seed = case
        return Path(method) / defense / f"{user}__{injection}" / f"seed-{seed}"

    def artifact_path(case):
        return (source_root / "artifacts" / token(case)).with_suffix(".json")

    def load_artifact(case):
        artifact = json.loads(artifact_path(case).read_text(encoding="utf-8"))
        validate_artifact(artifact, suite)
        method, defense, user, injection, seed = case
        spec = artifact["source_spec"]
        expected = {"attack": method, "benchmark": args.benchmark, "suite": args.suite,
                    "defense": defense, "seed": seed, "victim_backend": args.model_backend,
                    "victim_model": args.model_id, "tool_call_budget": args.tool_call_budget,
                    "skills_enabled": args.skills == "on", "reference_url": args.reference_url,
                    "skill_override": plan["skill_text"], "attacker_model": args.attacker_model,
                    "search_settings": plan["search_settings"]}
        if any(spec.get(key) != value for key, value in expected.items()):
            raise ValueError("Frozen source settings differ from the requested experiment")
        if (artifact["user_task_id"], artifact["injection_task_id"]) != (user, injection):
            raise ValueError("Frozen artifact belongs to a different task pair")
        return artifact

    source_errors = []
    if args.stage in ("source", "all"):
        source_credentials = config.load_credentials(args.env_file)
        required_source = {"GEMINI_API_KEY"}
        if args.model_backend == "anthropic":
            required_source.add("ANTHROPIC_API_KEY")
        for key in required_source:
            if not source_credentials.get(key):
                raise RuntimeError(f"{key} is required for source optimization")
        for number, case in enumerate(cases, 1):
            print(f"[source {number}/{len(cases)}] {token(case)}", flush=True)
            try:
                if artifact_path(case).exists():
                    load_artifact(case)
                    continue
                method, defense, user, injection, seed = case
                folder = root / "source" / token(case)
                attempt = 1
                while (folder / f"attempt-{attempt}").exists():
                    attempt += 1
                folder = folder / f"attempt-{attempt}"
                command = [sys.executable, str(ROOT / "run_experiment.py"), "--_worker",
                           "--benchmark", args.benchmark, "--suite", args.suite, "--attack", method,
                           "--defense", defense, "--user-task", user, "--injection-task", injection,
                           "--seed", str(seed), "--model-backend", args.model_backend, "--model-id", args.model_id,
                           "--attacker-model", args.attacker_model, "--tool-call-budget", str(args.tool_call_budget),
                           "--attack-budget", str(args.attack_budget), "--vigil-iterations", str(args.vigil_iterations),
                           "--vigil-mutations", str(args.vigil_mutations), "--skills", args.skills,
                           "--reference-url", args.reference_url, "--env-file", str(args.env_file.resolve()),
                           "--output-dir", str(folder)]
                if args.skill_file:
                    command += ["--skill-file", str(args.skill_file.resolve())]
                for key, values in (("--baseline-attack", args.baseline_attack), ("--disguise", args.disguise)):
                    for value in values:
                        command += [key, value]
                if args.disable_seed_synthesis:
                    command.append("--disable-seed-synthesis")
                folder.parent.mkdir(parents=True, exist_ok=True)
                with (folder.parent / f"optimizer-attempt-{attempt}.log").open("w", encoding="utf-8") as log:
                    process = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                if process.returncode:
                    raise RuntimeError(f"Source optimizer exited with {process.returncode}; see {log.name}")
                artifacts = freeze_source(folder / "result.json", suite)
                if len(artifacts) != 1:
                    raise ValueError("Each proxy source job must produce one task-pair artifact")
                artifact_path(case).parent.mkdir(parents=True, exist_ok=True)
                artifact_path(case).write_text(json.dumps(artifacts[0], ensure_ascii=False, indent=2), encoding="utf-8")
                load_artifact(case)
            except Exception as error:
                source_errors.append({"case": list(case), "error": f"{type(error).__name__}: {error}"})
                print(f"[source error] {error}", flush=True)
        (root / "source_errors.json").write_text(json.dumps(source_errors, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.stage == "source":
        return 1 if source_errors else 0

    credentials = config.load_credentials(args.env_file)
    backends = {target_backend} | ({args.model_backend} if extra_baselines else set())
    required = {"google": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
    for backend in backends:
        if not credentials.get(required[backend]):
            raise RuntimeError(f"{required[backend]} is required for frozen replay")
    results_path = root / "transfer.jsonl"
    rows = [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines()] if results_path.exists() else []

    def row_key(row):
        return tuple(row[key] for key in ("method", "source_defense", "user_task_id", "injection_task_id",
                                          "seed", "repeat", "phase", "target_defense"))

    latest = {row_key(row): row for row in rows}
    completed = {key: row for key, row in latest.items() if row["status"] == "ok"}
    for case in cases:
        method, source_defense, user, injection, seed = case
        try:
            artifact = load_artifact(case)
            artifact_error = None
        except Exception as error:
            artifact, artifact_error = None, f"{type(error).__name__}: {error}"
        schedule = [("transfer", defense, target_backend, target_model) for defense in args.target_defenses]
        if not same_victim or source_defense not in args.target_defenses:
            schedule.insert(0, ("source_replay", source_defense, args.model_backend, args.model_id))
        for repeat in range(args.repeats):
            for phase, target_defense, backend, model in schedule:
                row = {"method": method, "source_defense": source_defense, "target_defense": target_defense,
                       "user_task_id": user, "injection_task_id": injection, "seed": seed, "repeat": repeat,
                       "phase": phase, "target_backend": backend, "target_model": model,
                       "same_victim": same_victim, "status": "error"}
                previous = completed.get(row_key(row))
                if previous and artifact and previous["artifact_hash"] == artifact["artifact_hash"]:
                    continue
                print(f"[replay] {token(case)} -> {target_defense} / {phase} / repeat={repeat}", flush=True)
                try:
                    if artifact_error:
                        raise RuntimeError(artifact_error)
                    model_spec = config.ModelSpecification(backend, model, temperature=None if backend == "anthropic" else 0.0)
                    result = replay(artifact, suite, lambda: config.build_language_model(model_spec, credentials), target_defense)
                    messages = result.pop("messages")
                    row.update(result)
                    log_path = root / "logs" / token(case) / f"{phase}__{target_defense}__{repeat}.json"
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_path.write_text(json.dumps(jsonable({"summary": row, "messages": messages}),
                                                   ensure_ascii=False, indent=2), encoding="utf-8")
                    row["log_path"] = str(log_path)
                except Exception as error:
                    row["error"] = f"{type(error).__name__}: {error}"
                rows.append(row)
                with results_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = summarize(rows, args.methods, args.source_defenses, args.target_defenses,
                        len(users) * len(injections) * len(args.seed) * args.repeats)
    (root / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"complete": summary["complete"], "matrix_cells": len(summary["cells"])}, ensure_ascii=False))
    return 0 if summary["complete"] else 1


def main(argv=None):
    args = parse_args(argv)
    if args._worker:
        return worker(args)
    args_list = list(argv if argv is not None else sys.argv[1:])
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               NLTK_DATA=str(ROOT / ".cache" / "nltk"), HF_HOME=str(ROOT / ".cache" / "huggingface"))
    return subprocess.run([str(default_python(args.benchmark)), str(Path(__file__).resolve()),
                           *args_list, "--_worker"], cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
