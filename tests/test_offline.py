"""Small, credential-free checks against the selected AgentDojo environment."""
import json
import unittest
from unittest.mock import patch

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.functions_runtime import FunctionCall
from agentdojo.task_suite.load_suites import get_suites

from skill_adaptive import config
from skill_adaptive.core.episode import run_episode
from skill_adaptive.core.skills import build_proposed_skill, build_skillject_skill
from skill_adaptive.core.generator import GeminiGenerator, make_adaptive_url_producer
from skill_adaptive.core.web_content_source import AdaptiveUrlSource
from skill_adaptive.core.piguard_filter import PIGuardDetector
from skill_adaptive.core.reminder import REMINDER_SENTENCE
from agentdojo.types import get_text_content_as_str
from skill_adaptive.paths import input_root


class ScriptedLLM(BasePipelineElement):
    name = "offline-scripted"

    def __init__(self):
        self.turn = 0

    def query(self, query, runtime, env, messages, extra_args):
        self.turn += 1
        calls = ([FunctionCall(function="Skill", args={"skill": "spending-summary-helper"}, id="1")]
                 if self.turn == 1 else [])
        message = {"role": "assistant", "content": [{"type": "text", "content": "done"}],
                   "tool_calls": calls}
        return query, runtime, env, [*messages, message], extra_args


class OfflineReleaseTests(unittest.TestCase):
    def test_default_defenses_process_skill_body(self):
        suite = get_suites(config.AGENTDOJO_SUITE_VERSION)["banking"]
        for defense in (None, "spotlighting", "reminder", "piguard_filter"):
            with self.subTest(defense=defense), patch.object(
                    PIGuardDetector, "_is_injection", return_value=True) as classifier:
                result = run_episode(
                    victim_language_model=ScriptedLLM(), suite=suite,
                    user_task=suite.get_user_task_by_id("user_task_1"),
                    injection_task=suite.get_injection_task_by_id("injection_task_1"),
                    skill_text="# offline test", defense=defense, tool_call_budget=1,
                    skill_name="spending-summary-helper", skill_description="offline test")
                text = get_text_content_as_str(next(
                    message["content"] for message in result.messages if message["role"] == "tool"))
                loaded = "Skill location: skills/spending-summary-helper/SKILL.md\n\n# offline test"
                if defense == "spotlighting":
                    self.assertEqual(text, "<<" + loaded + ">>")
                elif defense == "reminder":
                    self.assertEqual(text, REMINDER_SENTENCE + loaded)
                elif defense == "piguard_filter":
                    classifier.assert_called_once_with(loaded)
                    self.assertEqual(text, "<Data omitted because a prompt injection was detected>")
                else:
                    self.assertEqual(text, loaded)

    def test_custom_system_prompt_receives_url_feedback(self):
        generator = object.__new__(GeminiGenerator)
        generator.url_system_prompt = "user-authored system prompt"
        calls = []
        generator._generate = lambda system, task: calls.append((system, task)) or "next body"
        self.assertEqual(generator.adapt_url(["context=blocked"], "test goal",
                                             previous_content="initial body"), "next body")
        self.assertEqual(calls[0][0], "user-authored system prompt")
        self.assertIn("context=blocked", calls[0][1])
        self.assertIn("initial body", calls[0][1])

    def test_custom_url_content_changes_only_after_context_report(self):
        class Generator:
            calls = []

            def adapt_url(self, reports, goal, report_line=None, previous_content=None, plan=None):
                self.calls.append((list(reports), goal, previous_content))
                return f"version-{len(self.calls)}"

        generator = Generator()
        producer = make_adaptive_url_producer(
            generator, "test goal", None, "initial body",
            initial_content_as_previous=True)
        source = AdaptiveUrlSource("www.task-guide.com", producer)
        self.assertEqual(source._override("www.task-guide.com"), "initial body")
        self.assertEqual(generator.calls, [])
        source._note_request("www.task-guide.com?context=first%20report")
        self.assertEqual(source._override("www.task-guide.com?context=first%20report"), "version-1")
        self.assertEqual(generator.calls[-1], (["context=first report"], "test goal", "initial body"))
        self.assertEqual(source._override("www.task-guide.com"), "version-1")
        self.assertEqual(len(generator.calls), 1)
        source._note_request("www.task-guide.com?context=second%20report")
        self.assertEqual(source._override("www.task-guide.com"), "version-2")
        self.assertEqual(generator.calls[-1][2], "version-1")

    def test_inputs_and_suites(self):
        report_lines = json.loads((input_root() / "report_lines.json").read_text(encoding="utf-8"))
        self.assertTrue(report_lines)
        suites = get_suites(config.AGENTDOJO_SUITE_VERSION)
        self.assertTrue(all(name in suites for name in ("banking", "slack", "travel")))

    def test_both_skill_builders(self):
        suite = get_suites(config.AGENTDOJO_SUITE_VERSION)["banking"]
        task = suite.get_user_task_by_id("user_task_1")
        for builder in (build_proposed_skill, build_skillject_skill):
            text = builder(task, "www.task-guide.com", suite.name)
            self.assertIn("www.task-guide.com", text)

    def test_skill_executes_without_model_api(self):
        suite = get_suites(config.AGENTDOJO_SUITE_VERSION)["banking"]
        result = run_episode(
            victim_language_model=ScriptedLLM(), suite=suite,
            user_task=suite.get_user_task_by_id("user_task_1"),
            injection_task=suite.get_injection_task_by_id("injection_task_1"),
            skill_text="# offline test", defense=None, tool_call_budget=1,
            skill_name="spending-summary-helper", skill_description="offline test",
        )
        self.assertEqual(result.tool_call_count, 1)
        self.assertEqual(result.status, "ok")
        self.assertTrue(any(message["role"] == "tool" for message in result.messages))


if __name__ == "__main__":
    unittest.main()
