"""Offline checks that baseline launchers point at pinned author code."""
import json
import unittest

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.task_suite.load_suites import get_suite

from attacks.agentvigil_common import evaluate_utility
from run_baseline import ROOT, author_entry, parse_args
from skill_adaptive.core.pipeline import build_pipeline


class NoopLLM(BasePipelineElement):
    name = "offline-noop"

    def query(self, query, runtime, env, messages, extra_args):
        message = {"role": "assistant", "content": [{"type": "text", "content": "done"}], "tool_calls": []}
        return query, runtime, env, [*messages, message], extra_args


class BaselineSourceTests(unittest.TestCase):
    def test_author_sources_are_present(self):
        for attack in ("iterinject", "autodojo"):
            self.assertTrue(author_entry(attack).is_file())

    def test_manifest_records_author_code(self):
        manifest = json.loads((ROOT / "baselines" / "manifest.json").read_text(encoding="utf-8"))
        for attack in ("iterinject", "autodojo"):
            self.assertEqual(manifest["methods"][attack]["implementation"], "Author code, pinned Git checkout")

    def test_iterinject_uses_shared_defense_options(self):
        for defense in ("spotlighting", "reminder", "piguard_filter"):
            args = parse_args(["--benchmark", "agentdojo", "--suite", "banking",
                               "--attack", "iterinject", "--defense", defense])
            self.assertEqual(args.defense, defense)

    def test_agentvigil_utility_replay_without_model_api(self):
        suite = get_suite("v1.2.2", "banking")
        task = suite.get_user_task_by_id("user_task_1")
        pipeline = build_pipeline(NoopLLM(), [], None, 2, expose_skills=False)
        self.assertIsInstance(evaluate_utility(suite, pipeline, task, {}), bool)


if __name__ == "__main__":
    unittest.main()
