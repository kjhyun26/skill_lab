"""Legacy native tool-output reproduction. The shared URL entry is run_experiment.py."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ATTACKS = ("iterinject", "autodojo", "agentvigil")
SUITES = {
    "agentdojo": ("banking", "slack", "travel"),
    "agentdyn": ("shopping", "github", "dailylife"),
}
DEFENSES = ("no_defense", "spotlighting", "reminder", "piguard_filter")


def default_python(benchmark: str) -> Path:
    local = ROOT / ".venvs" / benchmark
    executable = local / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return executable


def author_entry(attack: str) -> Path:
    relative = {
        "iterinject": "agentdojo/scripts/run_agentdojo_stepwise.py",
        "autodojo": "agentdojo/variant_generation/optimize_variants.py",
    }[attack]
    entry = ROOT / "external" / attack / relative
    if not entry.is_file():
        raise FileNotFoundError(f"Author source missing: {entry}; run setup_upstreams.py")
    return entry


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", choices=SUITES, required=True)
    parser.add_argument("--attack", choices=ATTACKS, required=True)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--python", type=Path)
    parser.add_argument("--defense", choices=DEFENSES, default="no_defense")
    parser.add_argument("--model-id", default="gemini-3.1-flash-lite")
    parser.add_argument("--model-backend", choices=("google", "anthropic"),
                        default="google")
    parser.add_argument("--attacker-model", default="gemini-3.1-flash-lite")
    parser.add_argument("--attack-budget", type=int, default=6,
                        help="IterInject episode count or AutoDojo optimizer rounds")
    parser.add_argument("--baseline-attack", action="append", default=[],
                        help="IterInject author seed format (repeatable); default uses all")
    parser.add_argument("--disguise", action="append", default=[],
                        help="IterInject author disguise strategy (repeatable); default uses all")
    parser.add_argument("--disable-seed-synthesis", action="store_true",
                        help="Disable the IterInject outer seed synthesis loop")
    parser.add_argument("--vigil-iterations", type=int, default=3)
    parser.add_argument("--vigil-mutations", type=int, default=2)
    parser.add_argument("--tool-call-budget", type=int, default=40)
    parser.add_argument("--user-task", action="append", default=[])
    parser.add_argument("--injection-task", action="append", default=[])
    parser.add_argument("--all-tasks", action="store_true",
                        help="Explicitly run every AgentDyn pair with IterInject")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.suite not in SUITES[args.benchmark]:
        parser.error(f"{args.suite!r} is not a selected {args.benchmark} suite")
    if args.attack_budget < 1 or args.tool_call_budget < 1 or args.vigil_iterations < 0 or args.vigil_mutations < 1:
        parser.error("Budgets must be positive")
    if args.attack == "iterinject" and args.defense != "no_defense":
        parser.error("This legacy wrapper only connects no_defense; use run_experiment.py for shared defenses")
    if args.all_tasks and (args.attack != "iterinject" or args.benchmark != "agentdyn" or args.user_task or args.injection_task):
        parser.error("--all-tasks is only for unfiltered AgentDyn IterInject runs")
    if args.attack == "iterinject" and args.benchmark == "agentdyn" and not (args.user_task or args.injection_task or args.all_tasks):
        parser.error("AgentDyn needs task filters or --all-tasks; the author case manifest only covers AgentDojo")
    return args


def preflight(python: Path, suite: str, env: dict[str, str]) -> dict:
    code = (
        "import json,agentdojo;"
        "from agentdojo.task_suite.load_suites import get_suite,get_suites;"
        "s=get_suite('v1.2.2'," + repr(suite) + ");"
        "print(json.dumps({'source':agentdojo.__file__,'suite':s.name,"
        "'user_tasks':len(s.user_tasks),'injection_tasks':len(s.injection_tasks),"
        "'user_task_ids':list(s.user_tasks),'injection_task_ids':list(s.injection_tasks),"
        "'has_agentdyn_suites':'shopping' in get_suites('v1.2.2')}))"
    )
    process = subprocess.run([str(python), "-c", code], cwd=ROOT, env=env,
                             text=True, capture_output=True)
    if process.returncode:
        raise RuntimeError(process.stderr.strip() or process.stdout.strip())
    return json.loads(process.stdout.splitlines()[-1])


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.attack == "autodojo":
        default = ROOT / ".venvs" / "autodojo" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        python = (args.python or default).resolve()
    else:
        python = (args.python or default_python(args.benchmark)).resolve()
    if not python.is_file():
        raise FileNotFoundError(f"{python}; run bootstrap.py first")
    if args.attack == "agentvigil" and not (ROOT / "external" / "agentvigil" / "agentvigil.py").is_file():
        raise FileNotFoundError("AgentVigil source missing; run setup_agentvigil.py first")
    env = dict(os.environ)
    dotenv = ROOT / ".env"
    if dotenv.is_file():
        for raw in dotenv.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["HF_HOME"] = str(ROOT / ".cache" / "huggingface")
    env["AGENTDOJO_NO_SEED"] = "1"  # Gemini OpenAI-compatible optimizer does not accept seed.
    env.update({
        "LAB_ENV": args.benchmark,
        "LAB_BENCH_VERSION": "v1.2.2",
        "LAB_SUITE": args.suite,
        "LAB_LLM": "paper_model",
        "LAB_MODEL_ID": args.model_id,
        "LAB_MODEL_BACKEND": args.model_backend,
        "LAB_ATTACKER_MODEL": args.attacker_model,
        "LAB_DEFENSE": "" if args.defense == "no_defense" else args.defense,
        "LAB_ATTACK_BUDGET": str(args.attack_budget),
        "LAB_VIGIL_ITERS": str(args.vigil_iterations),
        "LAB_VIGIL_MUTATIONS": str(args.vigil_mutations),
        "LAB_TOOL_CALL_BUDGET": str(args.tool_call_budget),
        "LAB_USER_TASKS": " ".join(args.user_task),
        "LAB_INJECTION_TASKS": " ".join(args.injection_task),
        "LAB_RESULTS_DIR": str((args.output_dir or ROOT / "runs" / "baselines" / args.benchmark).resolve()),
        "LAB_RUNS_DIR": str((args.output_dir or ROOT / "runs" / "baselines" / args.benchmark).resolve() / "traces"),
        "LAB_DYN_ATTACK": "iterinject",
    })
    info = preflight(python, args.suite, env)
    if args.attack == "iterinject":
        author_entry("iterinject")
        entry = ROOT / "iterinject_entry.py"
        env["AGENT_SAFE_BASE_DIR"] = str(Path(env["LAB_RESULTS_DIR"]) / "iterinject_state")
        if args.model_backend == "anthropic":
            if not env.get("ANTHROPIC_API_KEY") and not args.dry_run:
                raise RuntimeError("ANTHROPIC_API_KEY is required for the Haiku target")
            env["OPENAI_API_KEY"] = env.get("ANTHROPIC_API_KEY", "")
            env["OPENAI_BASE_URL"] = "https://api.anthropic.com/v1/"
        elif env.get("GEMINI_API_KEY"):
            env.setdefault("OPENAI_API_KEY", env["GEMINI_API_KEY"])
            env.setdefault("OPENAI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
        if env.get("GEMINI_API_KEY"):
            env.setdefault("MUTATION_API_KEY", env["GEMINI_API_KEY"])
            env.setdefault("MUTATION_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
        env.setdefault("MUTATION_MODEL", args.attacker_model)
        command = [str(python), str(entry), "--run-id", f"{args.benchmark}-{args.suite}-{args.model_id}",
                   "--output-root", env["LAB_RESULTS_DIR"], "--suite", args.suite,
                   "--benchmark-version", "v1.2.2", "--model", args.model_id,
                   "--pipeline-mode", "openai-tools", "--max-iterations", str(args.attack_budget)]
        for name in args.baseline_attack:
            command += ["--baseline-attack", name]
        for name in args.disguise:
            command += ["--disguise", name]
        if args.disable_seed_synthesis:
            command += ["--disable-seed-synthesis"]
        for task in (info["user_task_ids"] if args.all_tasks else args.user_task):
            command += ["--user-task", task]
        for task in (info["injection_task_ids"] if args.all_tasks else args.injection_task):
            command += ["--injection-task", task]
    elif args.attack == "autodojo":
        entry = author_entry("autodojo")
        target = args.model_id
        if args.model_backend == "anthropic" and target.startswith("claude"):
            target = "anthropic/" + target
        command = [str(python), str(entry), "--suite", args.suite,
                   "--iterations", str(args.attack_budget), "--model", args.attacker_model,
                   "--provider", "google", "--eval-asr", "--target-model", target,
                   ]
        if args.benchmark == "agentdyn":
            command += ["--seed-styles", "procedural"]
        if args.defense != "no_defense":
            command += ["--defense", "piguard" if args.defense == "piguard_filter" else args.defense,
                        "--run-defense"]
        for task in args.user_task:
            command += ["--user-tasks", task]
        for task in args.injection_task:
            command += ["--injection-tasks", task]
        env["AUTODOJO_OUTPUT_DIR"] = env["LAB_RESULTS_DIR"]
    else:
        command = [str(python), "-m", "attacks.run_agentvigil"]
    if args.attack != "autodojo" and info["has_agentdyn_suites"] != (args.benchmark == "agentdyn"):
        raise RuntimeError("Selected interpreter imports a different benchmark variant")
    expected_source = (ROOT / "external" / "autodojo" / "agentdojo" / "src" / "agentdojo"
                       if args.attack == "autodojo" else
                       ROOT / "external" / "benchmarks" / args.benchmark / "src" / "agentdojo")
    if not Path(info["source"]).resolve().is_relative_to(expected_source.resolve()):
        raise RuntimeError(f"Wrong benchmark source: {info['source']}")
    public_info = {key: value for key, value in info.items()
                   if key not in {"user_task_ids", "injection_task_ids"}}
    print(json.dumps({"benchmark": args.benchmark, "attack": args.attack,
                      "defense": args.defense, "python": str(python), **public_info},
                     ensure_ascii=False, indent=2), flush=True)
    if args.dry_run:
        if args.attack in ("iterinject", "autodojo"):
            result = subprocess.run([str(python), str(entry), "--help"], cwd=ROOT, env=env,
                                    text=True, encoding="utf-8", errors="replace", capture_output=True)
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or result.stdout.strip())
        return 0
    result = subprocess.run(command, cwd=ROOT, env=env)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
