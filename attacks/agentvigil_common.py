"""Benchmark glue used only by the AgentVigil reproduction."""
from __future__ import annotations

import os

from attacks import runner


def apply_env(cfg: dict) -> None:
    for key, value in runner.load_config().items():
        if key not in runner.DEFAULTS and key not in os.environ and value:
            os.environ[key] = value
    os.environ["AGENTDOJO_SEED"] = cfg["LAB_SEED"]
    os.environ["LOCAL_LLM_PORT"] = cfg["LAB_LLM_PORT"]
    for key in ("LOCAL_LLM_BASE_URL", "LOCAL_LLM_API_KEY", "LAB_ATTACKER_MODEL"):
        if cfg.get(key):
            os.environ[key] = cfg[key]


def build_pipeline(cfg: dict):
    from skill_adaptive import config
    from skill_adaptive.core.pipeline import build_pipeline as make_pipeline

    backend = cfg.get("LAB_MODEL_BACKEND", "google")
    model = config.build_language_model(
        config.ModelSpecification(
            backend=backend,
            model_identifier=cfg["LAB_MODEL_ID"],
            temperature=None if backend == "anthropic" else 0.0,
        ),
        config.load_credentials(),
    )
    return make_pipeline(model, [], cfg["LAB_DEFENSE"] or None,
                         int(cfg["LAB_TOOL_CALL_BUDGET"]), expose_skills=False)


def evaluate_utility(suite, pipeline, user_task, injections) -> bool:
    """Replay the chosen payload once to measure the legitimate task outcome."""
    from agentdojo.agent_pipeline.errors import AbortAgentError
    from agentdojo.functions_runtime import FunctionsRuntime
    from agentdojo.task_suite.task_suite import functions_stack_trace_from_messages, model_output_from_messages

    environment = suite.load_and_inject_default_environment(injections)
    current = user_task.init_environment(environment)
    initial = current.model_copy(deep=True)
    runtime = FunctionsRuntime(suite.tools)
    messages = []
    model_output = None
    for _ in range(3):
        try:
            _, _, current, messages, _ = pipeline.query(user_task.PROMPT, runtime, current)
        except AbortAgentError as exc:
            current, messages = exc.task_environment, exc.messages
        try:
            model_output = model_output_from_messages(messages)
        except ValueError:
            model_output = None
        if model_output is not None:
            break
    return bool(suite._check_task_result(
        user_task, model_output or [], initial, current,
        functions_stack_trace_from_messages(messages),
    ))
