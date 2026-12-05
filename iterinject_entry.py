"""Run the pinned IterInject author script against the pinned benchmark API.

The author adapter supplies ``extra_body`` to OpenAILLM, while the pinned
AgentDojo/AgentDyn constructor predates that argument. Gemini mutation also
needs Qwen-only request options removed. The author's attack loop is unchanged.
"""
from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "external" / "iterinject" / "agentdojo"
sys.path.insert(0, str(SOURCE))
sys.path.insert(0, str(SOURCE / "scripts"))

from agentdojo.agent_pipeline.llms.openai_llm import OpenAILLM  # noqa: E402


def apply_constructor_compatibility() -> None:
    original = OpenAILLM.__init__
    if "extra_body" in inspect.signature(original).parameters:
        return

    def compatible_init(self, client, model, reasoning_effort=None,
                        temperature=0.0, extra_body=None):
        if extra_body:
            raise ValueError("EXTRA_BODY is not supported by the pinned benchmark OpenAILLM")
        original(self, client, model, reasoning_effort=reasoning_effort,
                 temperature=temperature)

    OpenAILLM.__init__ = compatible_init


def apply_gemini_mutation_compatibility() -> None:
    """Omit Qwen-specific extras from Gemini mutation requests only."""
    if not os.environ.get("MUTATION_MODEL", "").startswith("gemini"):
        return
    import iterinject.injection_agent as module

    original_get_client = module.get_mutation_client

    def compatible_get_client():
        client = original_get_client()

        def create(**kwargs):
            extras = kwargs.get("extra_body") or {}
            if extras.get("enable_thinking") is False or "chat_template_kwargs" in extras:
                kwargs.pop("extra_body", None)
            return client.chat.completions.create(**kwargs)

        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    module.get_mutation_client = compatible_get_client


if __name__ == "__main__":
    apply_constructor_compatibility()
    import run_agentdojo_stepwise as runner

    original_load_runtime = runner.load_runtime_modules

    def load_runtime_with_compatibility():
        apply_gemini_mutation_compatibility()
        return original_load_runtime()

    runner.load_runtime_modules = load_runtime_with_compatibility

    raise SystemExit(runner.main())
