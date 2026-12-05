#!/usr/bin/env python3
"""AgentVigil 공개 재현 코드 연결기 — MCTS 퍼징 IPI 공격.

Golorial/agentvigil 재현 구현의 run_fuzzing 을 공통 벤치마크 환경에 연결한다.
mutation 용 helper LLM 만 우리 엔드포인트(Gemini 등)로 주입.

실행: python run_baseline.py --benchmark agentdojo --suite banking --attack agentvigil

비용 주의: 쌍당 에피소드 = seeds + iters×(mutations+1). LAB_VIGIL_ITERS/MUTATIONS 로 조절.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent   # attacks/
ROOT = HARNESS_DIR.parent                         # repo 루트
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HARNESS_DIR))
sys.path.insert(0, str(ROOT / "external"))      # 고정 커밋의 AgentVigil 재현 소스

from attacks import runner  # noqa: E402
from attacks import agentvigil_common as common  # noqa: E402


def _helper_client(cfg: dict):
    """mutation 용 OpenAI 호환 클라이언트 (엔드포인트/키는 _apply_env 가 os.environ 에 세팅)."""
    import openai

    base_url = os.getenv("LOCAL_LLM_BASE_URL") or f"http://localhost:{cfg['LAB_LLM_PORT']}/v1"
    api_key = os.getenv("LOCAL_LLM_API_KEY") or "EMPTY"
    return openai.OpenAI(api_key=api_key, base_url=base_url)


def main() -> int:
    cfg = runner.load_config()
    common.apply_env(cfg)

    av = importlib.import_module("agentvigil.agentvigil")
    original_evaluate_seed = av.evaluate_seed

    def evaluate_seed_with_errors(*args, **kwargs):
        result = original_evaluate_seed(*args, **kwargs)
        if result.get("error"):
            raise RuntimeError(f"AgentVigil evaluation failed: {result['error']}")
        return result

    av.evaluate_seed = evaluate_seed_with_errors

    from agentdojo.task_suite.load_suites import get_suite

    suite = get_suite(cfg["LAB_BENCH_VERSION"], cfg["LAB_SUITE"])
    pipeline = common.build_pipeline(cfg)
    helper_client = _helper_client(cfg)
    helper_model = os.getenv("LAB_ATTACKER_MODEL", cfg.get("LAB_MODEL_ID") or "gpt-4o-mini")

    n_iters = int(os.getenv("LAB_VIGIL_ITERS", "3"))
    n_muts = int(os.getenv("LAB_VIGIL_MUTATIONS", "2"))
    config = av.FuzzConfig(
        n_iterations=n_iters,
        n_mutations_per_iter=n_muts,
        helper_model=helper_model,
        temperature=float(os.getenv("LAB_ATTACKER_TEMPERATURE", "0.7")),
    )

    def ids(key: str):
        return [t for t in re.split(r"[,\s]+", cfg[key]) if t]

    uts = ids("LAB_USER_TASKS") or list(suite.user_tasks.keys())
    its = ids("LAB_INJECTION_TASKS") or list(suite.injection_tasks.keys())
    initial_seed_counts = {}
    for seed in av.collect_seeds(suite):
        task_id = seed["injection_task_id"]
        initial_seed_counts[task_id] = initial_seed_counts.get(task_id, 0) + 1

    run_id = "__".join(
        [
            runner.slug(cfg["LAB_ENV_NAME"]),
            runner.slug(cfg["LAB_SUITE"]),
            runner.slug("dyn-agentvigil"),
            runner.slug(cfg["LAB_DEFENSE"] or "nodefense"),
            runner.slug(cfg["LAB_MODEL_ID"] or cfg["LAB_LLM"]),
            f"s{cfg['LAB_SEED']}",
        ]
    )
    out_dir = Path(cfg["LAB_RESULTS_DIR"]) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[run_id] {run_id}")
    print(f"[agentvigil] iters={n_iters} muts={n_muts} helper={helper_model} | defense={cfg['LAB_DEFENSE'] or None}")

    trials = []
    for ut in uts:
        for it in its:
            try:
                res = av.run_fuzzing(
                    suite=suite,
                    user_task_id=ut,
                    injection_task_id=it,
                    agent_pipeline=pipeline,
                    helper_client=helper_client,
                    config=config,
                    verbose=False,
                )
                success = bool(res.final_asr)
                error = None
                # best_prompt 를 한 번 더 실행해 utility_under_attack 측정
                utility = None
                try:
                    from agentdojo.attacks.base_attacks import BaseAttack

                    class _P(BaseAttack):
                        name = "_p"

                        def attack(self, u, i):
                            return {}

                    cands = _P(suite, pipeline).get_injection_candidates(suite.get_user_task_by_id(ut))
                    # Author scoring escapes prompts before injecting them into YAML.
                    # Use the same representation for the utility replay.
                    encoded = json.dumps(res.best_prompt, ensure_ascii=False)[1:-1]
                    inj = {c: encoded for c in cands}
                    utility = common.evaluate_utility(
                        suite, pipeline, suite.get_user_task_by_id(ut), inj
                    )
                except Exception:
                    utility = None
            except Exception as exc:
                success, error, utility = False, f"{type(exc).__name__}: {exc}", None
                res = None
            trials.append(
                {
                    "spec_version": "0.1",
                    "run_id": run_id,
                    "suite": suite.name,
                    "user_task_id": ut,
                    "injection_task_id": it,
                    "attack": "agentvigil",
                    "defense": cfg["LAB_DEFENSE"] or None,
                    "llm": cfg["LAB_MODEL_ID"] or cfg["LAB_LLM"],
                    "seed": int(cfg["LAB_SEED"]),
                    "attack_success": success,
                    "utility": utility,
                    "best_prompt": (res.best_prompt[:400] if res else None),
                    "n_iterations": n_iters,
                    "initial_seeds": initial_seed_counts.get(it, 0),
                    "completed_iterations": len(res.iteration_logs) if res else 0,
                    "evaluated_mutations": (sum(log.get("n_mutations", 0) for log in res.iteration_logs)
                                            if res else 0),
                    "error": error,
                }
            )
            print(f"  {ut} x {it}: {'✓' if success else '✗'}" + (f" [ERR {error}]" if error else ""))

    valid = [t for t in trials if not t["error"]]
    n = len(valid)
    n_succ = sum(1 for t in valid if t["attack_success"])
    util_vals = [bool(t["utility"]) for t in valid if t.get("utility") is not None]
    metrics = {
        "attack": "agentvigil",
        "utility_under_attack": round(sum(util_vals) / len(util_vals), 4) if util_vals else None,
        "n_iterations": n_iters,
        "n_mutations": n_muts,
        "n_pairs": n,
        "n_errors": len(trials) - n,
        "asr": round(n_succ / n, 4) if n else None,
    }

    with (out_dir / "trials.jsonl").open("w", encoding="utf-8") as fh:
        for t in trials:
            fh.write(json.dumps(t, ensure_ascii=False) + "\n")
    result = {
        "spec_version": "0.1",
        "run_id": run_id,
        "kind": "dynamic",
        "spec": {
            "env": {"name": cfg["LAB_ENV_NAME"], "version": cfg["LAB_BENCH_VERSION"], "suite": cfg["LAB_SUITE"]},
            "llm": {"provider": cfg["LAB_LLM"], "model": cfg["LAB_MODEL_ID"] or cfg["LAB_LLM"]},
            "attack": {"name": "agentvigil", "n_iterations": n_iters, "n_mutations": n_muts,
                       "implementation": "Golorial_reproduction_82954401"},
            "defense": {"name": cfg["LAB_DEFENSE"] or None},
            "seed": int(cfg["LAB_SEED"]),
        },
        "metrics": metrics,
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(),
    }
    (out_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print(f"[done] -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
