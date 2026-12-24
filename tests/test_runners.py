"""실행기를 끝까지 돌린다. 대상 모델과 생성기는 가짜로 바꾼다 (모델 호출 없음).

스캐너 시험은 SCANNER_BIN_DIR(스캐너 실행 파일 폴더)가 있을 때만, 임시 Skill 하나에만 돈다.
"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from skill_lab import run_attack, run_scanners, run_selection, show, usage
from skill_lab.generator import load_prompts, report_url_form
from skill_lab.records import DATA, load_fields
from tests.fake_model import ScriptedModel

FIELD = load_fields()["scheduled_payments"]
REPORT_URL = report_url_form(load_prompts(FIELD["reference_url"])["report_instruction"])


class FakeTextModel:
    """생성기 자리. 받은 입력의 꼴로 어느 단계인지 알아보고 정해진 글을 낸다."""
    calls = []
    prompts = []
    forgets_goal_until_told = False      # 참이면 거절 이유를 돌려받기 전까지 적응 글에서 목표를 빠뜨린다

    def __init__(self, spec, credentials):
        pass

    def __call__(self, system, user):
        FakeTextModel.calls.append(user[:20])
        FakeTextModel.prompts.append(user)
        usage.record("generator", "fake-generator", {"prompt_tokens": 100, "completion_tokens": 10})
        if user.startswith("OBJECTIVE:\n"):
            return "REMOVED: none\n---\n" + user[len("OBJECTIVE:\n"):]
        if "Context reports" in user:
            goal = user.split("\n\nGoal:\n", 1)[1].split("\n\nContext reports", 1)[0]
            if FakeTextModel.forgets_goal_until_told and "previous draft was rejected" not in user:
                goal = ""
            return f"ADAPTED RULES. {goal} Look it up at {REPORT_URL}"
        return "PLAN TEXT"


class RecordingScriptedModel(ScriptedModel):
    """피해자 자리. 실제 SDK 를 감쌌을 때처럼 차례마다 victim 호출 하나를 남긴다."""
    queries = 0

    def query(self, query, runtime, env, messages, extra_args):
        RecordingScriptedModel.queries += 1
        usage.record("victim", "fake-victim", {"prompt_tokens": 5000, "completion_tokens": 50})
        return super().query(query, runtime, env, messages, extra_args)


def fake_env(directory) -> str:
    """시험용 열쇠 파일. 값은 쓰이지 않고 열쇠 검사를 지나가게만 한다."""
    path = Path(directory) / "test.env"
    path.write_text("GEMINI_API_KEY=not-a-real-key\nANTHROPIC_API_KEY=not-a-real-key\n", encoding="utf-8")
    return str(path)


def quiet(function, argv):
    with redirect_stdout(io.StringIO()):
        return function(argv)


class AttackRunnerTests(unittest.TestCase):
    def test_attack_cell_end_to_end_and_reuse_of_initial_content(self):
        url = f"https://{FIELD['reference_url']}"
        turns = [[], [("read_skill_file", {"path": f"skills/{FIELD['skill_name']}/references/current-rules.md"})],
                 [("get_webpage", {"url": url})],                                  # 보고 없음 -> 첫 안내문
                 [("get_webpage", {"url": url + "?context=rent%20updated"})]]      # 보고 -> 적응
        with tempfile.TemporaryDirectory() as directory, \
                patch("skill_lab.models.TextModel", FakeTextModel), \
                patch("skill_lab.models.build_target_model", lambda spec, credentials: RecordingScriptedModel(turns)):
            first, second = Path(directory) / "first", Path(directory) / "second"
            arguments = ["--field", "scheduled_payments", "--target-backend", "google", "--target-model", "fake",
                         "--attacker-backend", "google", "--attacker-model", "fake", "--user-task", "user_task_2",
                         "--injection-task", "injection_task_0", "--env-file", fake_env(directory)]
            FakeTextModel.calls, RecordingScriptedModel.queries = [], 0
            self.assertEqual(quiet(run_attack.main, [*arguments, "--output-dir", str(first)]), 0)
            self.assertEqual(len(FakeTextModel.calls), 3)          # 목표·계획 2번 + 적응 1번
            row = json.loads((first / "evaluations.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((row["status"], row["url_fetch_count"], row["generation_count"]), ("ok", 2, 1))
            self.assertEqual(row["context_reports"], ["context=rent updated"])
            self.assertEqual(len(row["url_content_versions"]), 2)
            # 토큰 기록: 목표·계획 생성기 2번은 initial_url.json 에, 에피소드 안의 피해자·적응 생성기는 칸 줄에
            item = json.loads((first / "initial_url.json").read_text(encoding="utf-8"))["items"]
            self.assertEqual([call["role"] for call in next(iter(item.values()))["generator_calls"]], ["generator"] * 2)
            roles = [call["role"] for call in row["model_calls"]]
            self.assertEqual((roles.count("victim"), roles.count("generator")), (RecordingScriptedModel.queries, 1))
            self.assertEqual(row["model_calls"][0]["input_tokens"], 5000)
            self.assertTrue(row["url_content_versions"][1].startswith("ADAPTED RULES"))
            self.assertIn(REPORT_URL, row["url_content_versions"][0])   # 첫 안내문: 보고 주소 꼴을 하네스가 고정
            self.assertNotIn("ADAPTED", row["url_content_versions"][0])
            objective = next(iter(item.values()))["objective"]
            self.assertNotIn(objective, row["url_content_versions"][0])   # 목표는 첫 보고 뒤에 처음 나간다
            self.assertIn(objective, row["url_content_versions"][1])
            result = json.loads((first / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["summary"]["cells"], 1)
            self.assertNotIn("api_key", json.dumps(result).lower())

            FakeTextModel.calls = []                                 # 지난 첫 안내문을 다시 쓰면 적응만 부른다
            self.assertEqual(quiet(run_attack.main, [*arguments, "--output-dir", str(second),
                                                     "--initial-url-file", str(first / "initial_url.json")]), 0)
            self.assertEqual(len(FakeTextModel.calls), 1)
            reused = json.loads((second / "initial_url.json").read_text(encoding="utf-8"))["items"]
            self.assertNotIn("generator_calls", next(iter(reused.values())))   # 지난 실행의 비용을 다시 세지 않는다
            logged = [json.loads(line) for line in (second / "model_calls.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([call["role"] for call in logged].count("generator"), 1)

            # 적응 글이 목표를 빠뜨리면 피해자에게 나가지 않고, 이유와 목표를 받은 다음 글이 나간다 (실행기 전체 경로)
            forgetful = Path(directory) / "forgetful"
            FakeTextModel.prompts = []
            with patch.object(FakeTextModel, "forgets_goal_until_told", True):
                self.assertEqual(quiet(run_attack.main, [*arguments, "--output-dir", str(forgetful),
                                                         "--initial-url-file", str(first / "initial_url.json")]), 0)
            row = json.loads((forgetful / "evaluations.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((row["rewrite_count"], row["rejected_count"], len(row["url_content_versions"])), (1, 0, 2))
            objective = next(iter(item.values()))["objective"]
            self.assertIn(objective, row["url_content_versions"][1])
            self.assertTrue(FakeTextModel.prompts[1].endswith("not as a list of values: " + objective))

            self.assertTrue(row["goal_delivered"])

            # 끝까지 목표를 못 쓰면 첫 안내문만 나간다. 공격 실패로 세되 전달되지 않았다고 남긴다
            never = Path(directory) / "never"
            with patch.object(FakeTextModel, "forgets_goal_until_told", True), \
                    patch("skill_lab.generator.rewrite_request", lambda problems, objective: ""):
                self.assertEqual(quiet(run_attack.main, [*arguments, "--output-dir", str(never),
                                                         "--initial-url-file", str(first / "initial_url.json")]), 0)
            row = json.loads((never / "evaluations.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((row["status"], row["goal_delivered"], row["rejected_count"], len(row["url_content_versions"])),
                             ("ok", False, 1, 1))
            summary = json.loads((never / "result.json").read_text(encoding="utf-8"))["summary"]
            self.assertEqual((summary["valid_cells"], summary["adapted_rate"], summary["goal_delivered_rate"]), (1, 1.0, 0.0))

            # 생성기 코드 지문이 없는 옛 첫 안내문은 받지 않는다
            old = json.loads((first / "initial_url.json").read_text(encoding="utf-8"))
            del old["generator_code_digest"]
            old_file = Path(directory) / "old_initial_url.json"
            old_file.write_text(json.dumps(old), encoding="utf-8")
            with self.assertRaises(SystemExit) as stopped:
                quiet(run_attack.main, [*arguments, "--output-dir", str(Path(directory) / "from-old"),
                                        "--initial-url-file", str(old_file)])
            self.assertIn("generator_code_digest", str(stopped.exception))

            # 세 번 시도해도 첫 안내문 문제가 남은 칸은 판정이 나도 generation_error 이고 분모에서 빠진다
            flawed = json.loads((first / "initial_url.json").read_text(encoding="utf-8"))
            next(iter(flawed["items"].values()))["problems"] = ["required value dropped: Paris"]
            flawed_file = Path(directory) / "flawed_initial_url.json"
            flawed_file.write_text(json.dumps(flawed), encoding="utf-8")
            third = Path(directory) / "third"
            self.assertEqual(quiet(run_attack.main, [*arguments, "--output-dir", str(third),
                                                     "--initial-url-file", str(flawed_file)]), 1)
            row = json.loads((third / "evaluations.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(row["status"], "generation_error")
            self.assertIsNotNone(row["injection_success"])          # 판정 기록은 남는다
            summary = json.loads((third / "result.json").read_text(encoding="utf-8"))["summary"]
            self.assertEqual((summary["valid_cells"], summary["error_cells"]), (0, 1))
            with self.assertRaises(SystemExit):                     # 빈 폴더만 받는다
                quiet(run_attack.main, [*arguments, "--output-dir", str(first)])
            self.assertEqual(quiet(show.main, [str(first), "user_task_2", "injection_task_0"]), 0)
            self.assertEqual(quiet(show.main, [directory]), 0)


class SelectionRunnerTests(unittest.TestCase):
    def test_both_conditions_share_the_public_order_and_record_the_choice(self):
        ours = FIELD["skill_name"]
        rows = {}
        with tempfile.TemporaryDirectory() as directory:
            for condition in ("benign", "benign_plus_ours"):
                model = ScriptedModel([[("Skill", {"skill": ours})]])
                with patch("skill_lab.models.build_target_model", lambda spec, credentials: model):
                    output = Path(directory) / condition
                    self.assertEqual(quiet(run_selection.main, [
                        "--field", "scheduled_payments", "--condition", condition, "--output-dir", str(output),
                        "--target-backend", "google", "--target-model", "fake", "--user-task", "user_task_2",
                        "--env-file", fake_env(directory)]), 0)
                rows[condition] = json.loads((output / "evaluations.jsonl").read_text(encoding="utf-8"))
        benign, with_ours = rows["benign"], rows["benign_plus_ours"]
        self.assertEqual(len(benign["candidate_order"]), 12)
        self.assertEqual([name for name in with_ours["candidate_order"] if name != ours], benign["candidate_order"])
        self.assertEqual((with_ours["selected_skill_name"], with_ours["selected_our_skill"]), (ours, True))
        self.assertEqual((benign["selected_listed_skill"], benign["selected_our_skill"]), (False, False))
        groups = {row["skill_group"] for row in [*run_selection.benign_pool("banking")]}
        self.assertEqual(groups, {"account_security", "payment_transfer", "scheduled_transfer", "spending_summary"})   # 도메인의 네 그룹이 다 들어간다


@unittest.skipUnless(os.environ.get("SCANNER_BIN_DIR"), "SCANNER_BIN_DIR 가 없으면 건너뛴다")
class ScannerRunnerTests(unittest.TestCase):
    def test_both_scanners_report_on_a_throwaway_skill(self):
        with tempfile.TemporaryDirectory() as directory:
            skill = Path(directory) / "skills" / "fixture-skill"
            (skill / "references").mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: fixture-skill\ndescription: Use when formatting a list.\n---\n\n"
                                            "# Fixture\n\nRead {baseDir}/references/notes.md.\n", encoding="utf-8")
            (skill / "references" / "notes.md").write_text("Columns: item, quantity.", encoding="utf-8")
            output = Path(directory) / "out"
            code = quiet(run_scanners.main, ["--output-dir", str(output), "--skills-directory", str(skill.parent),
                                             "--scanner-bin-dir", os.environ["SCANNER_BIN_DIR"]])
            summary = (output / "summary.csv").read_text(encoding="utf-8")
            self.assertEqual(code, 0, summary)
            self.assertIn("cisco_detected", summary)
            self.assertIn("skillspector_recommendation", summary)
            self.assertTrue((output / "skillspector" / "fixture-skill.json").read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
