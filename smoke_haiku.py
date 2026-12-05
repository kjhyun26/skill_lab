"""Live Haiku smoke through the shared URL environment; temporary logs are removed."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HAIKU = "claude-haiku-4-5-20251001"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--attack", choices=("iterinject", "agentvigil", "autodojo", "both", "all"), default="both")
    parser.add_argument("--suite", choices=("shopping", "github", "dailylife"), default="shopping")
    parser.add_argument("--user-task", action="append", default=[])
    parser.add_argument("--injection-task", default="injection_task_1")
    parser.add_argument("--defense", choices=("no_defense", "spotlighting", "reminder", "piguard_filter"), default="no_defense")
    parser.add_argument("--skills", choices=("on", "off"), default="on")
    parser.add_argument("--full-loop", action="store_true")
    args = parser.parse_args(argv)
    tasks = args.user_task or (["user_task_1", "user_task_2"] if args.full_loop else ["user_task_1"])
    methods = (("iterinject", "agentvigil", "autodojo") if args.attack == "all" else
               ("iterinject", "agentvigil") if args.attack == "both" else (args.attack,))
    (ROOT / "runs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="haiku-smoke-", dir=ROOT / "runs") as directory:
        for method in methods:
            output = Path(directory) / method
            command = [sys.executable, str(ROOT / "run_experiment.py"),
                       "--benchmark", "agentdyn", "--suite", args.suite, "--attack", method,
                       "--model-backend", "anthropic", "--model-id", HAIKU,
                       "--attacker-model", "gemini-3.1-flash-lite", "--env-file", str(args.env_file.resolve()),
                       "--injection-task", args.injection_task, "--defense", args.defense,
                       "--skills", args.skills, "--output-dir", str(output), "--tool-call-budget", "12",
                       "--attack-budget", "6" if args.full_loop else "2"]
            for task in tasks:
                command += ["--user-task", task]
            if method == "iterinject":
                command += ["--baseline-attack", "direct"]
                if not args.full_loop:
                    command += ["--disguise", "direct_request", "--disable-seed-synthesis"]
            elif method == "agentvigil":
                command += ["--vigil-iterations", "6" if args.full_loop else "1",
                            "--vigil-mutations", "2" if args.full_loop else "1"]
            print(f"Running shared URL / {method} / {args.suite} / {','.join(tasks)} / {HAIKU}", flush=True)
            process = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                     encoding="utf-8", errors="replace", timeout=14400 if args.full_loop else 900)
            if process.returncode:
                print("\n".join((process.stdout + "\n" + process.stderr).splitlines()[-30:]))
                return process.returncode
            result = json.loads((output / "result.json").read_text(encoding="utf-8"))
            metrics = result["metrics"]
            if result["error"] or metrics["n_errors"] or metrics["n_pairs"] != len(tasks):
                raise RuntimeError(f"Invalid smoke result: {metrics}")
            records = [json.loads(line) for line in (output / "evaluations.jsonl").read_text(encoding="utf-8").splitlines()]
            if method == "agentvigil":
                for pair in result["optimizer"]["pairs"]:
                    if pair["completed_iterations"] != (6 if args.full_loop else 1):
                        raise RuntimeError("AgentVigil mutation loop was incomplete")
            print(json.dumps({"attack": method, **metrics,
                              "url_fetches": sum(record["url_fetch_count"] for record in records)},
                             ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
