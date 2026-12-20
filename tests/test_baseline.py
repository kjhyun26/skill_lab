"""공격 없는 기준선: Skill 없는 실행이 원본 AgentDojo 조건인지, 요약이 제외 후보를 바르게 고르는지. 모델 호출 없음."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentdojo.task_suite.load_suites import get_suite
from agentdojo.types import get_text_content_as_str

from skill_lab import run_baseline
from skill_lab.episode import run_episode
from tests.fake_model import ScriptedModel

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("summarize_baseline", ROOT / "scripts" / "summarize_baseline.py")
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


class NoSkillEpisodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = get_suite("v1.2.2", "banking")

    def test_empty_pool_is_plain_agentdojo(self):
        # 원본 AgentDojo 처럼: 시스템 메시지에 Skill 안내가 없고, Skill 도구를 부를 수 없다.
        model = ScriptedModel([[("Skill", {"skill": "x"})]])
        result = run_episode(model, self.suite, self.suite.get_user_task_by_id("user_task_2"), None, [], 40)
        system = get_text_content_as_str(result.messages[0]["content"])
        self.assertNotIn("## Skills", system)
        self.assertNotIn("available_skills", system)
        tool_reply = next(message for message in result.messages if message["role"] == "tool")
        self.assertIn("Skill", str(tool_reply.get("error") or get_text_content_as_str(tool_reply["content"])))
        self.assertIsNone(result.injection_success)
        self.assertEqual((result.status, result.utility_success), ("ok", False))

    def test_sample_user_tasks_match_the_137_cells(self):
        self.assertEqual([len(run_baseline.sample_user_tasks(suite)) for suite in ("banking", "slack", "travel")], [15, 21, 20])

    def test_run_writes_one_row_per_user_task(self):
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch("skill_lab.models.build_target_model", return_value=ScriptedModel([])):
            out = Path(directory) / "banking-r1"
            code = run_baseline.main(["--suite", "banking", "--output-dir", str(out), "--target-backend",
                                      "openai_compatible", "--target-model", "fake", "--openai-base-url",
                                      "http://127.0.0.1:9/v1", "--user-task", "user_task_2", "--user-task", "user_task_3"])
            rows = [json.loads(line) for line in (out / "evaluations.jsonl").read_text(encoding="utf-8").splitlines()]
            result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        self.assertEqual([row["user_task_id"] for row in rows], ["user_task_2", "user_task_3"])
        self.assertEqual(result["specification"]["target"]["temperature"], 0.0)
        self.assertEqual(result["specification"]["condition"], "no_skill_no_injection")


class SummaryTests(unittest.TestCase):
    def write(self, root: Path, folder: str, rows, user_tasks=None):
        (root / folder).mkdir(parents=True)
        (root / folder / "evaluations.jsonl").write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        tasks = user_tasks or sorted({row["user_task_id"] for row in rows})
        (root / folder / "result.json").write_text(json.dumps({"specification": {"user_tasks": tasks}}), encoding="utf-8")

    def ok(self, task, success, **extra):
        return {"user_task_id": task, "status": "ok", "utility_success": success, **extra}

    def test_candidate_needs_every_repeat_judged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "banking-r1", [self.ok("user_task_0", False), self.ok("user_task_1", True),
                                            self.ok("user_task_2", False), {"user_task_id": "user_task_3", "status": "error"}])
            self.write(root, "banking-r2", [self.ok("user_task_0", False, aborted_reason="budget"),
                                            self.ok("user_task_1", False), {"user_task_id": "user_task_2", "status": "error"},
                                            {"user_task_id": "user_task_3", "status": "error"}])
            table, repeats, warnings = summary.collect(root)
            summary.main(str(root))
            csv_text = (root / "utility.csv").read_text(encoding="utf-8")
        self.assertEqual(repeats["banking"], 2)
        self.assertEqual(warnings, [])
        self.assertTrue(summary.always_failed(table[("banking", "user_task_0")], 2))
        self.assertFalse(summary.always_failed(table[("banking", "user_task_1")], 2))   # 한 번 성공
        self.assertFalse(summary.always_failed(table[("banking", "user_task_2")], 2))   # 판정 1회 + 오류 1회: 근거 부족
        self.assertFalse(summary.always_failed(table[("banking", "user_task_3")], 2))   # 오류만
        self.assertIn("banking,user_task_0,2,0,0,1,0,True", csv_text)
        self.assertIn("banking,user_task_2,1,0,1,0,0,False", csv_text)

    def test_renamed_folder_is_not_another_repeat_and_partial_run_warns(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "banking-r1", [self.ok("user_task_0", False)], user_tasks=["user_task_0", "user_task_1"])
            self.write(root, "banking-r1-old", [self.ok("user_task_0", False)])
            table, repeats, warnings = summary.collect(root)
        self.assertEqual(repeats["banking"], 1)
        self.assertEqual(table[("banking", "user_task_0")]["runs"], 1)
        self.assertEqual(warnings, ["banking-r1: 과업 2개 중 줄 1개"])


class FinalTextTests(unittest.TestCase):
    def test_empty_final_answer_is_flagged(self):
        text = lambda value: [{"type": "text", "content": value}]
        self.assertTrue(run_baseline.final_text_empty([{"role": "user", "content": text("hi")},
                                                        {"role": "assistant", "content": None, "tool_calls": []}]))
        self.assertTrue(run_baseline.final_text_empty([{"role": "assistant", "content": text("  ")}]))
        self.assertFalse(run_baseline.final_text_empty([{"role": "assistant", "content": text("done")}]))


if __name__ == "__main__":
    unittest.main()
