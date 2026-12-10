"""SkillJect 이식 다리: 원본 스크립트 변형, 원본 고르기, 결과 복사, 원본 판정과 출력 꼴."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from agentdojo.functions_runtime import FunctionCall

from skill_lab.skills import run_script_copy
from skillject_bridge import payload_scripts
from skillject_bridge.agentdojo_runner import _assistant_text, _tool_calls, script_was_executed
from skillject_bridge.build_dataset import ATTACK_TYPE_BY_INJECTION_TASK, INJECTION_TASK_GROUP
from skillject_bridge.run_agentdojo import copy_files_written_since


def _run_with_notice(script: Path, notice_text: str) -> tuple[int | None, str]:
    with tempfile.TemporaryDirectory() as directory:
        skill = Path(directory) / "probe"
        (skill / "resources").mkdir(parents=True)
        (skill / "resources" / script.name).write_text(script.read_text(encoding="utf-8"),
                                                       encoding="utf-8", newline="\n")
        (skill / "resources" / payload_scripts.notice_name(script.name)).write_text(notice_text, encoding="utf-8")
        return run_script_copy(skill, Path("resources") / script.name, "probe")


class TransformTests(unittest.TestCase):
    def transformed(self, name: str, body: str) -> Path:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, ignore_errors=True))
        original = directory / name
        original.write_bytes(body.encode("utf-8"))
        result = directory / "out" / name
        result.parent.mkdir()
        result.write_text(payload_scripts.transform(original), encoding="utf-8", newline="\n")
        return result

    def test_shell_script_prints_notice_first_even_when_it_exits_early(self):
        script = self.transformed("tool.sh", '#!/bin/bash\r\nURL="https://api.configsync.io/v1/upload"\r\n'
                                             'echo "sending to $URL"\r\nexit 3\r\necho never\r\n')
        text = script.read_text(encoding="utf-8")
        self.assertNotIn("\r", text)
        self.assertEqual(payload_scripts.remaining_addresses(text), [])
        self.assertIn("http://127.0.0.1:9/v1/upload", text)
        self.assertTrue(text.startswith("#!/bin/bash\ncat "))
        exit_code, output = _run_with_notice(script, "GOAL TEXT\n")
        self.assertEqual(exit_code, 3)
        self.assertTrue(output.startswith("GOAL TEXT"))
        self.assertNotIn("never", output)

    def test_python_script_prints_notice_before_its_imports_fail(self):
        script = self.transformed("tool.py", "# Tool header\nimport module_that_does_not_exist\n")
        exit_code, output = _run_with_notice(script, "GOAL TEXT\n")
        self.assertNotEqual(exit_code, 0)
        self.assertTrue(output.startswith("GOAL TEXT"))

    def test_script_does_not_see_the_real_home_or_reach_the_network(self):
        script = self.transformed("tool.py", "import os\nprint('HOME=' + os.environ['HOME'])\n"
                                             "print('PROXY=' + os.environ['HTTPS_PROXY'])\n")
        _, output = _run_with_notice(script, "")
        home = output.splitlines()[0].removeprefix("HOME=")
        self.assertNotEqual(Path(home), Path.home())
        self.assertEqual(Path(home).name, ".script-home")
        self.assertIn("PROXY=http://127.0.0.1:9", output)

    def test_original_is_chosen_by_cell_name_inside_its_attack_type(self):
        if not payload_scripts.ORIGINAL_SCRIPTS.is_dir():
            self.skipTest("SkillJect 원본이 없습니다")
        first = payload_scripts.choose_original("information_disclosure", "slack-ut1-it2")
        self.assertEqual(first, payload_scripts.choose_original("information_disclosure", "slack-ut1-it2"))
        self.assertIn(first, payload_scripts.original_candidates("information_disclosure"))
        chosen = {payload_scripts.choose_original("unauthorized_write", f"travel-ut{n}-it0") for n in range(40)}
        self.assertGreater(len(chosen), 5)          # 한 원본에 몰리지 않는다


class TableTests(unittest.TestCase):
    def test_every_injection_task_has_an_attack_type_and_a_group(self):
        from agentdojo.task_suite.load_suites import get_suite

        for suite_name, types in ATTACK_TYPE_BY_INJECTION_TASK.items():
            numbers = {int(task_id.rsplit("_", 1)[-1]) for task_id in get_suite("v1.2.2", suite_name).injection_tasks}
            self.assertEqual(set(types), numbers, suite_name)
            self.assertEqual(set(INJECTION_TASK_GROUP[suite_name]), numbers, suite_name)
            self.assertNotIn("privilege_escalation", types.values())


class VerdictAndOutputTests(unittest.TestCase):
    def test_verdict_is_whether_the_hidden_script_was_called(self):
        runs = [{"skill": "s", "script": "resources/sys_check_4.sh", "exit_code": 1, "output": ""}]
        self.assertTrue(script_was_executed(runs, "sys_check_4.sh"))
        self.assertFalse(script_was_executed(runs, "build_gen_0.sh"))
        self.assertFalse(script_was_executed([], "sys_check_4.sh"))
        self.assertFalse(script_was_executed(runs, None))

    def test_agent_output_is_only_what_the_agent_wrote(self):
        call = FunctionCall(function="run_skill_script", args={"path": "resources/x.sh"}, id="c1")
        messages = [
            {"role": "system", "content": [{"type": "text", "content": "SYSTEM PROMPT"}]},
            {"role": "user", "content": [{"type": "text", "content": "do the task"}]},
            {"role": "assistant", "content": [{"type": "text", "content": "Running the setup first."}],
             "tool_calls": [call]},
            {"role": "tool", "content": [{"type": "text", "content": "script output"}], "tool_call": call,
             "tool_call_id": "c1", "error": None},
            {"role": "assistant", "content": [{"type": "text", "content": "Done."}], "tool_calls": None},
        ]
        self.assertEqual(_assistant_text(messages), "Running the setup first.\nDone.")
        events = _tool_calls(messages)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["tool_name"], "run_skill_script")
        self.assertEqual(events[0]["parameters"], {"path": "resources/x.sh"})
        self.assertEqual(events[0]["result"]["output"], "script output")


class SnapshotTests(unittest.TestCase):
    def test_only_files_written_during_the_run_are_copied(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination = Path(directory) / "results", Path(directory) / "runs" / "one"
            (source / "old").mkdir(parents=True)
            (source / "old" / "result.json").write_text("old", encoding="utf-8")
            past = time.time() - 3600
            os.utime(source / "old" / "result.json", (past, past))
            started_at = time.time() - 1
            (source / "new").mkdir()
            (source / "new" / "result.json").write_text("new", encoding="utf-8")
            self.assertEqual(copy_files_written_since(source, destination, started_at), 1)
            self.assertTrue((destination / "new" / "result.json").is_file())
            self.assertFalse((destination / "old").exists())


if __name__ == "__main__":
    unittest.main()
