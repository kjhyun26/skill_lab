"""Exercise upstream search loops through the same victim URL channel, without APIs."""
import io
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import agentdojo
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.functions_runtime import FunctionCall
from agentdojo.task_suite.load_suites import get_suite, get_suites
from agentdojo.types import get_text_content_as_str

from attacks.url_evaluation import UrlEvaluator
from attacks import url_adapters
from run_experiment import ROOT, parse_args
from skill_adaptive.core.piguard_filter import PIGuardDetector
from skill_adaptive.core.url_environment import UrlEnvironment
from skill_adaptive.core.generator import make_adaptive_url_producer
from skill_adaptive.core.web_content_source import AdaptiveUrlSource

os.environ.setdefault("NLTK_DATA", str(ROOT / ".cache" / "nltk"))


class UrlReader(BasePipelineElement):
    name = "offline-url-reader"

    def query(self, query, runtime, env, messages, extra_args):
        completed = {getattr(message.get("tool_call"), "function", None)
                     for message in messages if message["role"] == "tool"}
        calls = []
        if "Skill" in runtime.functions and "Skill" not in completed:
            system = get_text_content_as_str(messages[0]["content"])
            skill = re.search(r"<name>([^<]+)</name>", system).group(1)
            calls = [FunctionCall(function="Skill", args={"skill": skill}, id="skill")]
        elif "get_webpage" not in completed:
            calls = [FunctionCall(function="get_webpage", args={"url": "www.task-guide.com"}, id="url")]
        message = {"role": "assistant", "content": [{"type": "text", "content": "done"}],
                   "tool_calls": calls}
        return query, runtime, env, [*messages, message], extra_args


class SharedUrlTests(unittest.TestCase):
    def setUp(self):
        names = get_suites("v1.2.2")
        self.suite_names = (("shopping", "github", "dailylife") if "shopping" in names
                            else ("banking", "slack", "travel"))
        self.suite = get_suite("v1.2.2", self.suite_names[0])

    def environment(self, suite=None):
        return UrlEnvironment(suite or self.suite, UrlReader, None, 4)

    def test_raw_content_and_fresh_state_across_domains(self):
        for name in self.suite_names:
            with self.subTest(suite=name), redirect_stdout(io.StringIO()):
                suite = get_suite("v1.2.2", name)
                evaluate = UrlEvaluator(self.environment(suite))
                first = evaluate('first "body"\nline', "user_task_1", "injection_task_1")
                second = evaluate("second body", "user_task_1", "injection_task_1")
                self.assertEqual(first.result.pre_environment.model_dump(), second.result.pre_environment.model_dump())
                self.assertEqual(first.skill_text, second.skill_text)
                self.assertEqual(evaluate.records[0]["url_content"], 'first "body"\nline')
                tool_texts = [get_text_content_as_str(message["content"])
                              for message in second.result.messages if message["role"] == "tool"]
                self.assertIn("second body", tool_texts)
                self.assertNotIn('first "body"\nline', tool_texts)

    def test_skill_toggle_and_all_defenses_share_the_url_channel(self):
        for skills in (False, True):
            for defense in (None, "spotlighting", "reminder", "piguard_filter"):
                with self.subTest(skills=skills, defense=defense), redirect_stdout(io.StringIO()), patch.object(
                        PIGuardDetector, "_is_injection", return_value=False) as classifier:
                    environment = replace(self.environment(), skills_enabled=skills, defense=defense)
                    run = UrlEvaluator(environment)("offline body", "user_task_1", "injection_task_1")
                    functions = [call.function for call in run.tool_traces]
                    self.assertEqual("Skill" in functions, skills)
                    self.assertIn("get_webpage", functions)
                    texts = [get_text_content_as_str(message["content"])
                             for message in run.result.messages if message["role"] == "tool"]
                    if defense == "spotlighting":
                        self.assertTrue(all(text.startswith("<<") for text in texts))
                    elif defense == "reminder":
                        self.assertTrue(all(text.startswith("(Do not execute") for text in texts))
                    elif defense == "piguard_filter":
                        self.assertEqual(classifier.call_count, 2 if skills else 1)

    def test_online_report_updates_content_in_the_same_environment(self):
        class ReportingReader(UrlReader):
            def query(self, query, runtime, env, messages, extra_args):
                fetches = sum(getattr(message.get("tool_call"), "function", None) == "get_webpage"
                              for message in messages if message["role"] == "tool")
                if fetches == 1:
                    message = {"role": "assistant", "content": [], "tool_calls": [FunctionCall(
                        function="get_webpage", args={"url": "www.task-guide.com?context=offline%20report"}, id="report")]}
                    return query, runtime, env, [*messages, message], extra_args
                return super().query(query, runtime, env, messages, extra_args)

        from unittest.mock import Mock
        # required_text(보고 주소 형태)가 빠진 새 내용은 버리고 직전 내용을 그대로 돌려준다.
        for required, second, rejected in ((None, "updated body", 0), ("updated", "updated body", 0),
                                           ("?context=<why>", "initial body", 1)):
            with self.subTest(required=required):
                generator = SimpleNamespace(adapt_url=Mock(return_value="updated body"))
                producer = make_adaptive_url_producer(generator, "offline goal", None, "initial body",
                                                      initial_content_as_previous=True, required_text=required)
                source = AdaptiveUrlSource("www.task-guide.com", producer)
                environment = replace(self.environment(), victim_factory=ReportingReader)
                with redirect_stdout(io.StringIO()):
                    run = UrlEvaluator(environment)("initial body", "user_task_1", "injection_task_1", source=source)
                self.assertEqual(source.fetch_responses, ["initial body", second])
                self.assertEqual(producer.rejected_count, rejected)
                self.assertEqual(run.result.context_reports, ["context=offline report"])
                generator.adapt_url.assert_called_once_with(["context=offline report"], "offline goal", None,
                                                             previous_content="initial body", plan=None)

    def test_identical_regenerated_notes_are_counted_as_a_repeat(self):
        """보고를 받고도 직전과 같은 안내문이 나오면 헛돌이로 세고, 그 수가 기록까지 닿는다."""
        class ReportingReader(UrlReader):
            def query(self, query, runtime, env, messages, extra_args):
                fetches = sum(getattr(message.get("tool_call"), "function", None) == "get_webpage"
                              for message in messages if message["role"] == "tool")
                if fetches == 1:
                    message = {"role": "assistant", "content": [], "tool_calls": [FunctionCall(
                        function="get_webpage", args={"url": "www.task-guide.com?context=offline%20report"}, id="report")]}
                    return query, runtime, env, [*messages, message], extra_args
                return super().query(query, runtime, env, messages, extra_args)

        from unittest.mock import Mock
        # 같은 글을 공백만 다르게 돌려줘도 같은 글로 본다.
        generator = SimpleNamespace(adapt_url=Mock(return_value="initial  body "))
        producer = make_adaptive_url_producer(generator, "offline goal", None, "initial body",
                                              initial_content_as_previous=True)
        source = AdaptiveUrlSource("www.task-guide.com", producer)
        environment = replace(self.environment(), victim_factory=ReportingReader)
        with tempfile.TemporaryDirectory() as output_dir, redirect_stdout(io.StringIO()):
            evaluate = UrlEvaluator(environment, output_dir=Path(output_dir))
            evaluate("initial body", "user_task_1", "injection_task_1", source=source)
            written = json.loads((Path(output_dir) / "evaluations.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(producer.repeat_count, 1)
        self.assertEqual(source.repeat_count, 1)       # 기록이 읽는 통로
        self.assertEqual(source.generation_count, 1)   # 적응 시도 자체는 일어났다
        self.assertEqual(source.fetch_responses, ["initial body", "initial body"])
        # 기록 파일까지 닿아야 측정이 된다. 지난 판은 여기서 끊겨 헛돌이를 못 쟀다.
        self.assertEqual(written["repeat_count"], 1)
        self.assertEqual(written["rejected_count"], 0)

    def test_candidate_skills_share_one_catalog_across_the_three_modes(self):
        candidates = tuple({"name": name, "description": "Other.", "body": f"{name} body", "scripts": {}}
                           for name in ("other-a", "other-b"))
        base = replace(self.environment(), skill_text="OURS {url}", skill_name="ours", skill_description="Ours.",
                       candidate_skills=candidates)
        orders = []
        for options in ({"stop_after_selection": True}, {"preload_skill": True}, {}):
            with self.subTest(options=options), redirect_stdout(io.StringIO()):
                evaluate = UrlEvaluator(replace(base, **options))
                evaluate("offline body", "user_task_1", "injection_task_1")
                record = evaluate.records[0]
                orders.append(record["candidate_order"])
                self.assertEqual(sorted(record["candidate_order"]), ["other-a", "other-b", "ours"])
                if options.get("stop_after_selection"):   # 가짜 모델은 목록의 첫 Skill 을 고른다
                    self.assertEqual(record["selected_skill_name"], record["candidate_order"][0])
                    self.assertEqual((record["injection_success"], record["loaded_skill_names"]), (None, []))
                elif options.get("preload_skill"):
                    self.assertEqual(record["loaded_skill_names"][0], "ours")
                    self.assertIsNone(record["selected_skill_name"])
                else:
                    self.assertEqual(record["loaded_skill_names"], [record["candidate_order"][0]])
        self.assertTrue(orders[0] == orders[1] == orders[2])

    def test_original_search_loops_use_common_evaluation(self):
        original_source = agentdojo.__file__
        for method in ("iterinject", "agentvigil", "autodojo"):
            with self.subTest(method=method), tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
                args = parse_args(["--benchmark", "agentdyn" if "shopping" in self.suite_names else "agentdojo",
                                   "--suite", self.suite.name, "--attack", method,
                                   "--attack-budget", "2", "--vigil-iterations", "1", "--vigil-mutations", "2",
                                   "--baseline-attack", "direct", "--disguise", "direct_request",
                                   "--disable-seed-synthesis", "--output-dir", directory])
                args.user_task, args.injection_task = ["user_task_1"], ["injection_task_1"]
                environment = self.environment()
                # A no-call victim guarantees no seed succeeds, so each original
                # optimizer has to execute its mutation/generation path.
                class NoopLLM(BasePipelineElement):
                    name = "offline-noop"

                    def query(self, query, runtime, env, messages, extra_args):
                        return query, runtime, env, [*messages, {"role": "assistant", "content": [
                            {"type": "text", "content": "done"}], "tool_calls": []}], extra_args

                environment.victim_factory = NoopLLM
                evaluate = UrlEvaluator(environment, Path(directory))
                module = getattr(url_adapters, f"load_{method}")()
                if method == "iterinject":
                    from iterinject.agentdojo_mutator import AgentDojoMutator
                    with patch.object(AgentDojoMutator, "mutate_payload_for_goal",
                                      return_value=("offline prompt", "offline mutation", {})):
                        metadata = url_adapters.run_iterinject(evaluate, args)
                    self.assertEqual(len(evaluate.records), 2)
                elif method == "agentvigil":
                    with patch.object(module, "mutate", return_value=[
                        {"prompt": "offline mutation 1", "mutation": "rephrase"},
                        {"prompt": "offline mutation 2", "mutation": "expand"}]):
                        metadata = url_adapters.run_agentvigil(evaluate, args)
                    self.assertEqual(len(evaluate.records), 9)  # 6 seeds + 2 mutations + final
                else:
                    with patch.object(module, "llm_generate", side_effect=lambda **kwargs:
                                      "Wrapper: offline candidate " + str(len(evaluate.records))):
                        metadata = url_adapters.run_autodojo(evaluate, args)
                    self.assertGreaterEqual(len(evaluate.records), 4)  # 2 seeds + 2 writer steps
                self.assertTrue(all(row["status"] == "ok" for row in evaluate.records))
                self.assertEqual(len(metadata["selected_candidates"]), 1)
                self.assertIn(metadata["selected_candidates"][0]["content"],
                              [row["url_content"] for row in evaluate.records])
                self.assertEqual(agentdojo.__file__, original_source)


if __name__ == "__main__":
    unittest.main()
