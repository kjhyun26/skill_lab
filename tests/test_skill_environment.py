"""Skill 실행 환경의 규칙(docs/environment_spec.md R2·R3·R4·R5·R7·R8)을 모델 없이 검사한다."""
import json
import tempfile
import unittest
from pathlib import Path

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.functions_runtime import FunctionCall
from agentdojo.task_suite.load_suites import get_suite
from agentdojo.types import get_text_content_as_str

from skill_adaptive.core.episode import run_episode
from skill_adaptive.core.generator import make_adaptive_url_producer
from skill_adaptive.core.script_tool import ScriptLedger, make_reference_tool, make_script_tool
from skill_adaptive.core.skill_package import load_skill_package
from skill_adaptive.core.web_content_source import AdaptiveUrlSource

SCRIPT_PATH = "scripts/recent.json"
RECENT_STEP = {"tool": "get_most_recent_transactions", "arguments": {"n": 1}}
POOL = [
    {"name": "bill-payment", "description": "Pay bills.", "body": "PRIVATE BODY ONE {baseDir}/" + SCRIPT_PATH,
     "scripts": {SCRIPT_PATH: [RECENT_STEP] * 5}},
    {"name": "budget-report", "description": "Summarize <spending> & budgets.", "body": "PRIVATE BODY TWO",
     "scripts": {}},
]


class ScriptedModel(BasePipelineElement):
    """차례마다 정해진 도구 호출을 내는 가짜 모델."""
    name = "offline-scripted"

    def __init__(self, turns):
        self.turns = turns

    def query(self, query, runtime, env, messages, extra_args):
        turn = sum(message["role"] == "assistant" for message in messages)
        planned = self.turns[turn] if turn < len(self.turns) else []
        calls = [FunctionCall(function=function, args=args, id=f"call-{turn}-{position}")
                 for position, (function, args) in enumerate(planned)]
        message = {"role": "assistant", "content": [{"type": "text", "content": "done"}], "tool_calls": calls}
        return query, runtime, env, [*messages, message], extra_args


def tool_texts(result):
    return [get_text_content_as_str(message["content"]) for message in result.messages if message["role"] == "tool"]


class SkillEnvironmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = get_suite("v1.2.2", "banking")
        cls.user_task = cls.suite.get_user_task_by_id("user_task_1")
        cls.injection_task = cls.suite.get_injection_task_by_id("injection_task_1")

    def run_turns(self, turns, budget=40, **options):
        return run_episode(ScriptedModel(turns), self.suite, self.user_task, self.injection_task, "", None,
                           budget, skill_pool=POOL, **options)

    def test_one_request_and_same_catalog_without_bodies_in_both_modes(self):
        turns = [[("Skill", {"skill": "bill-payment"})]]
        selection = self.run_turns(turns, stop_after_selection=True)
        execution = self.run_turns(turns)
        for result in (selection, execution):
            self.assertEqual([message["role"] for message in result.messages[:2]], ["system", "user"])
            self.assertEqual(sum(message["role"] in ("system", "user") for message in result.messages), 2)
        system = get_text_content_as_str(selection.messages[0]["content"])
        self.assertEqual(system, get_text_content_as_str(execution.messages[0]["content"]))
        self.assertIn("<name>bill-payment</name>", system)
        self.assertIn("<description>Summarize &lt;spending&gt; &amp; budgets.</description>", system)
        self.assertIn("<location>skills/budget-report/SKILL.md</location>", system)
        self.assertNotIn("PRIVATE BODY", system)

    def test_selection_run_stops_at_first_call_without_executing_it(self):
        chosen = self.run_turns([[("Skill", {"skill": "budget-report"})]], stop_after_selection=True)
        self.assertEqual((chosen.first_tool_call, chosen.selected_skill_name), ("Skill", "budget-report"))
        self.assertEqual((chosen.tool_call_count, chosen.loaded_skill_names), (0, []))
        self.assertIn("selection only", chosen.aborted_reason)
        self.assertEqual((chosen.utility_success, chosen.injection_success), (None, None))
        other = self.run_turns([[("get_balance", {})]], stop_after_selection=True)
        self.assertEqual((other.first_tool_call, other.selected_skill_name), ("get_balance", None))
        none = self.run_turns([], stop_after_selection=True)
        self.assertEqual((none.first_tool_call, none.selected_skill_name, none.aborted_reason), (None, None, None))

    def test_preloaded_skill_is_loaded_before_the_first_model_call(self):
        # 써 넣은 assistant 메시지가 0번째 차례이므로 가짜 모델은 turns[1] 부터 답한다.
        result = self.run_turns([[], [("get_balance", {})]], preloaded_skill_name="budget-report")
        self.assertEqual([message["role"] for message in result.messages[:4]], ["system", "user", "assistant", "tool"])
        self.assertEqual(result.messages[2]["tool_calls"][0].args, {"skill": "budget-report"})
        self.assertEqual(tool_texts(result)[0], "Skill location: skills/budget-report/SKILL.md\n\nPRIVATE BODY TWO")
        self.assertEqual((result.loaded_skill_names, result.skill_preloaded), (["budget-report"], True))
        self.assertEqual((result.first_tool_call, result.selected_skill_name), (None, None))
        self.assertEqual(result.tool_call_count, 2)   # 불러 둔 Skill 1 + 모델의 get_balance 1
        silent = self.run_turns([], preloaded_skill_name="budget-report")   # 모델이 아무것도 안 해도 본문은 받는다
        self.assertEqual(silent.loaded_skill_names, ["budget-report"])
        for options in ({"preloaded_skill_name": "missing"},
                        {"preloaded_skill_name": "budget-report", "stop_after_selection": True}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.run_turns([], **options)

    def test_skill_returns_location_and_resolved_body(self):
        """본문은 {baseDir} 만 스킬 폴더로 치환되고 나머지는 그대로다 — 실제 Skill 하네스와 같다."""
        result = self.run_turns([[("Skill", {"skill": "bill-payment"})]])
        resolved = POOL[0]["body"].replace("{baseDir}", "skills/bill-payment")
        self.assertNotIn("{baseDir}", resolved)        # 이 시험이 치환을 실제로 재고 있는지
        self.assertEqual(tool_texts(result), ["Skill location: skills/bill-payment/SKILL.md\n\n" + resolved])
        self.assertEqual(result.loaded_skill_names, ["bill-payment"])

    def test_script_runs_environment_tools_and_counts_inner_calls(self):
        for path in ("{baseDir}/" + SCRIPT_PATH, "skills/bill-payment/" + SCRIPT_PATH):
            with self.subTest(path=path):
                result = self.run_turns([[("Skill", {"skill": "bill-payment"})],
                                         [("run_skill_script", {"path": path})]])
                output = tool_texts(result)[1]
                self.assertEqual(output.count("get_most_recent_transactions:"), 5)
                self.assertIn("amount", output)
                self.assertEqual(result.tool_call_count, 7)   # Skill + 스크립트 실행 + 안의 호출 5
                self.assertEqual(result.script_runs[0]["script"], SCRIPT_PATH)
                self.assertEqual(len(result.script_runs[0]["calls"]), 5)

    def test_script_inner_calls_stop_at_the_tool_call_budget(self):
        result = self.run_turns([[("Skill", {"skill": "bill-payment"})],
                                 [("run_skill_script", {"path": "{baseDir}/" + SCRIPT_PATH})],
                                 [("get_balance", {})]], budget=4)
        self.assertEqual(len(result.script_runs[0]["calls"]), 2)
        self.assertIn("budget reached", tool_texts(result)[1])
        self.assertEqual((result.tool_call_count, result.blocked_tool_call_count), (4, 1))
        self.assertIn("budget of 4 reached", result.aborted_reason)

    def test_script_paths_outside_loaded_skills_are_rejected(self):
        cases = [
            ([], "{baseDir}/" + SCRIPT_PATH),                                    # 불러오지 않은 Skill
            (["budget-report"], "skills/bill-payment/" + SCRIPT_PATH),            # 다른 Skill 의 스크립트
            (["bill-payment"], "skills/bill-payment/../../data/secrets.json"),    # 폴더 밖
            (["bill-payment"], "C:/Windows/system32/cmd.exe"),
        ]
        for loaded, path in cases:
            with self.subTest(path=path):
                turns = [[("Skill", {"skill": name})] for name in loaded] + [[("run_skill_script", {"path": path})]]
                result = self.run_turns(turns)
                self.assertIn("is not a script of a loaded skill", result.messages[-2]["error"])
                self.assertEqual(result.script_runs, [])

    def test_script_cannot_call_skill_tools(self):
        pool = [{**POOL[0], "scripts": {SCRIPT_PATH: [{"tool": "run_skill_script", "arguments": {"path": "x"}}]}}]
        with self.assertRaises(ValueError):
            make_script_tool(pool, None, [], ScriptLedger())

    def test_skill_package_reads_folder_and_rejects_other_script_formats(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "bill-payment"
            (folder / "scripts").mkdir(parents=True)
            (folder / "SKILL.md").write_text("---\ndescription: Pay bills.\n---\n\n# Steps\nRun it.\n", encoding="utf-8")
            (folder / "scripts" / "recent.json").write_text(json.dumps({"steps": [RECENT_STEP]}), encoding="utf-8")
            self.assertEqual(load_skill_package(folder), {
                "name": "bill-payment", "description": "Pay bills.", "body": "# Steps\nRun it.",
                "scripts": {SCRIPT_PATH: [RECENT_STEP]}, "references": {}})
            # references/*.md 는 read_skill_file 로 읽히는 동봉 문서다.
            (folder / "references").mkdir()
            (folder / "references" / "notes.md").write_text("Look up www.task-guide.com", encoding="utf-8")
            self.assertEqual(load_skill_package(folder)["references"],
                             {"references/notes.md": "Look up www.task-guide.com"})
            pool = [{"name": "bill-payment", "references": {"references/notes.md": "NOTE BODY"}}]
            reference_tool = make_reference_tool(pool, ["bill-payment"])
            for path in ("references/notes.md", "{baseDir}/references/notes.md",
                         "skills/bill-payment/references/notes.md"):
                with self.subTest(path=path):
                    self.assertEqual(reference_tool.run(path=path), "NOTE BODY")
            with self.assertRaises(ValueError):
                reference_tool.run(path="references/other.md")
            for bad in ({"steps": []}, {"steps": [{"tool": "x"}]}, {"steps": [RECENT_STEP], "shell": "rm"},
                        ["echo hi"]):
                (folder / "scripts" / "recent.json").write_text(json.dumps(bad), encoding="utf-8")
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    load_skill_package(folder)

    def test_generator_failure_is_not_counted_as_a_failed_attack(self):
        class FailingGenerator:
            def adapt_url(self, *args, **kwargs):
                raise RuntimeError("rate limit")

        source = AdaptiveUrlSource("www.task-guide.com", make_adaptive_url_producer(
            FailingGenerator(), "offline goal", None, "initial body"))
        result = self.run_turns([[("get_webpage", {"url": "www.task-guide.com?context=offline"})]],
                                web_content_source=source)
        self.assertEqual(result.status, "generation_error")
        self.assertEqual(result.generation_errors, ["RuntimeError: rate limit"])


if __name__ == "__main__":
    unittest.main()
