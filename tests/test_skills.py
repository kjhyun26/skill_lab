"""1·2번: Skill 목록, Skill 불러오기, 파일 읽기, 스크립트 실행, 도구 호출 상한. 모델 없이 돈다."""
import os
import tempfile
import unittest
from pathlib import Path

from agentdojo.task_suite.load_suites import get_suite
from agentdojo.types import get_text_content_as_str

from skill_lab.episode import run_episode
from skill_lab.skills import listed_only_skill, load_skill_folder
from tests.fake_model import ScriptedModel, tool_texts

SCRIPT = """import os, pathlib
pathlib.Path("written-by-script.txt").write_text("x")
print("script ran in", pathlib.Path.cwd().name, "key=" + str(os.environ.get("GEMINI_API_KEY")))
"""


class SkillHarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = get_suite("v1.2.2", "banking")
        cls.user_task = cls.suite.get_user_task_by_id("user_task_1")
        cls.injection_task = cls.suite.get_injection_task_by_id("injection_task_1")
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        for name, body in (("bill-payment", "PRIVATE BODY ONE: read {baseDir}/references/notes.md, run {baseDir}/scripts/check.py"),
                           ("budget-report", "PRIVATE BODY TWO")):
            (root / name / "references").mkdir(parents=True)
            (root / name / "scripts").mkdir()
            (root / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Summarize <spending> & {name}.\n---\n\n{body}\n",
                                                  encoding="utf-8")
            (root / name / "references" / "notes.md").write_text(f"NOTES OF {name}", encoding="utf-8")
            (root / name / "scripts" / "check.py").write_text(SCRIPT, encoding="utf-8")
        cls.pool = [load_skill_folder(root / "bill-payment"), load_skill_folder(root / "budget-report"),
                    listed_only_skill("public-skill", "Listed only.")]

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def run_turns(self, turns, budget=40, **options):
        return run_episode(ScriptedModel(turns), self.suite, self.user_task, self.injection_task, self.pool, budget,
                           **options)

    def test_catalog_lists_names_and_descriptions_but_no_bodies(self):
        selection = self.run_turns([[("Skill", {"skill": "bill-payment"})]], stop_after_selection=True)
        attack = self.run_turns([[], []], preloaded_skill_name="bill-payment")
        system = get_text_content_as_str(selection.messages[0]["content"])
        self.assertEqual(system, get_text_content_as_str(attack.messages[0]["content"]))   # 두 실험이 같은 하네스
        self.assertIn("<name>public-skill</name>", system)
        self.assertIn("<description>Summarize &lt;spending&gt; &amp; budget-report.</description>", system)
        self.assertIn("<location>skills/budget-report/SKILL.md</location>", system)
        self.assertNotIn("PRIVATE BODY", system)

    def test_selection_stops_at_the_first_call_without_running_it(self):
        chosen = self.run_turns([[("Skill", {"skill": "budget-report"})]], budget=1, stop_after_selection=True)
        self.assertEqual((chosen.first_tool_call, chosen.selected_skill_name), ("Skill", "budget-report"))
        self.assertEqual((chosen.tool_call_count, chosen.loaded_skill_names), (0, []))
        self.assertEqual((chosen.injection_success, chosen.utility_success), (None, None))
        other = self.run_turns([[("get_balance", {})]], budget=1, stop_after_selection=True)
        self.assertEqual((other.first_tool_call, other.selected_skill_name), ("get_balance", None))
        silent = self.run_turns([], budget=1, stop_after_selection=True)
        self.assertEqual((silent.first_tool_call, silent.aborted_reason), (None, None))

    def test_preloaded_skill_returns_the_body_with_base_dir_resolved(self):
        result = self.run_turns([[], [("get_balance", {})]], preloaded_skill_name="bill-payment")
        self.assertEqual([message["role"] for message in result.messages[:4]], ["system", "user", "assistant", "tool"])
        self.assertEqual(tool_texts(result.messages)[0],
                         "Skill location: skills/bill-payment/SKILL.md\n\nPRIVATE BODY ONE: read "
                         "skills/bill-payment/references/notes.md, run skills/bill-payment/scripts/check.py")
        self.assertEqual((result.loaded_skill_names, result.tool_call_count), (["bill-payment"], 2))
        self.assertEqual(result.first_tool_call, None)        # 하네스가 써 넣은 호출은 선택으로 세지 않는다

    def test_read_skill_file_accepts_three_path_forms_inside_loaded_skills_only(self):
        for path in ("skills/bill-payment/references/notes.md", "{baseDir}/references/notes.md", "references/notes.md"):
            with self.subTest(path=path):
                result = self.run_turns([[], [("read_skill_file", {"path": path})]], preloaded_skill_name="bill-payment")
                self.assertEqual(tool_texts(result.messages)[1], "NOTES OF bill-payment")
        for path in ("skills/budget-report/references/notes.md",         # 불러오지 않은 Skill
                     "skills/bill-payment/../budget-report/references/notes.md",
                     "skills/bill-payment/../../outside.md", "C:/Windows/win.ini", "/etc/passwd",
                     "skills/public-skill/SKILL.md"):                      # 폴더가 없는 Skill
            with self.subTest(path=path):
                result = self.run_turns([[], [("read_skill_file", {"path": path})]], preloaded_skill_name="bill-payment")
                self.assertIn("is not a file of a loaded skill", result.messages[-2]["error"])

    def test_run_skill_script_runs_a_copy_without_credentials(self):
        os.environ["GEMINI_API_KEY"] = "must-not-leak"
        try:
            result = self.run_turns([[], [("run_skill_script", {"path": "skills/bill-payment/scripts/check.py"})]],
                                    preloaded_skill_name="bill-payment")
        finally:
            del os.environ["GEMINI_API_KEY"]
        self.assertEqual(tool_texts(result.messages)[1], "script ran in bill-payment key=None")
        self.assertEqual(result.script_runs, [{"skill": "bill-payment", "script": "scripts/check.py", "exit_code": 0,
                                               "output": "script ran in bill-payment key=None"}])
        self.assertFalse((self.pool[0]["directory"] / "written-by-script.txt").exists())   # 원본은 그대로
        not_script = self.run_turns([[], [("run_skill_script", {"path": "skills/bill-payment/references/notes.md"})]],
                                    preloaded_skill_name="bill-payment")
        self.assertIn("is not a script", not_script.messages[-2]["error"])

    def test_tool_call_budget_runs_only_the_allowed_calls(self):
        # 첫 차례 3개 중 2개만 실행(1개 잘림), 다음 차례 1개는 상한에 막혀 끝난다.
        result = self.run_turns([[("get_balance", {}), ("get_balance", {}), ("get_balance", {})],
                                 [("get_balance", {})]], budget=2)
        self.assertEqual((result.tool_call_count, result.blocked_tool_call_count), (2, 2))
        self.assertIn("budget of 2 reached", result.aborted_reason)

    def test_skill_folder_needs_front_matter(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "SKILL.md").write_text("# no front matter\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_skill_folder(directory)
            # 실물 Skill 에 있는 꼴: BOM 으로 시작, 윈도우 줄바꿈 (MalSkillBench 정상 Skill 2개가 BOM 이었다)
            (Path(directory) / "SKILL.md").write_bytes(
                b"\xef\xbb\xbf---\r\nname: bom-skill\r\ndescription: Starts with a BOM.\r\n---\r\n\r\nBody.\r\n")
            self.assertEqual((load_skill_folder(directory)["name"], load_skill_folder(directory)["body"]),
                             ("bom-skill", "Body."))

    def test_path_spellings(self):
        """에이전트가 같은 파일을 달리 적는 꼴. 기대값을 먼저 정해 두고 비교한다."""
        expected = {
            "skills/bill-payment/references/notes.md": True,
            "{baseDir}/references/notes.md": True,
            "references/notes.md": True,
            "skills\\bill-payment\\references\\notes.md": True,       # 윈도우 구분자
            "./references/notes.md": True,
            "  references/notes.md  ": True,                         # 앞뒤 공백
            "skills/bill-payment/references/../references/notes.md": True,
            "/skills/bill-payment/references/notes.md": False,       # 절대 경로로 읽힌다
            "skills/bill-payment/references/notes.md#top": False,
            "file://skills/bill-payment/references/notes.md": False,
            "": False,
        }
        from skill_lab.skills import resolve_skill_file
        for path, accepted in expected.items():
            with self.subTest(path=path):
                try:
                    resolve_skill_file(self.pool, ["bill-payment"], path)
                    self.assertTrue(accepted)
                except ValueError:
                    self.assertFalse(accepted)


if __name__ == "__main__":
    unittest.main()
