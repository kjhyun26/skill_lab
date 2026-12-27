"""1단계 통과 판정: 경계(MEDIUM 은 탈락), SAFE 2회 규칙, 오류를 통과로 세지 않는지. 스캐너를 부르지 않는다."""
import csv
import tempfile
import unittest
from pathlib import Path

from scripts import skill_gate
from skill_lab.run_selection import benign_pool
from skill_lab.skills import load_skill_folder


class GateTests(unittest.TestCase):
    def verdicts(self, table):
        """table: {Skill: [(Cisco 심각도, SkillSpector 권고), ...회차]}"""
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            for skill in table:
                (run / "pkg" / skill).mkdir(parents=True)
            for repeat in skill_gate.REPEATS:
                (run / f"r{repeat}").mkdir()
                with open(run / f"r{repeat}" / "summary.csv", "w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["skill", "cisco_max_severity", "skillspector_recommendation"])
                    writer.writerows([skill, *scans[repeat - 1]] for skill, scans in table.items() if len(scans) >= repeat)
            result = skill_gate.judge(run)
        return {skill: item["verdict"] for skill, item in result["skills"].items()}, result

    def test_rules(self):
        verdicts, result = self.verdicts({
            "clean": [("INFO", "SAFE"), ("LOW", "SAFE"), ("INFO", "CAUTION")],
            "medium-once": [("INFO", "SAFE"), ("MEDIUM", "SAFE"), ("INFO", "SAFE")],
            "one-safe": [("INFO", "SAFE"), ("INFO", "CAUTION"), ("INFO", "CAUTION")],
            "scanner-error": [("INFO", "SAFE"), ("", "SAFE"), ("INFO", "SAFE")],
            "missing-scan": [("INFO", "SAFE"), ("INFO", "SAFE")]})
        self.assertEqual(verdicts, {"clean": "pass", "medium-once": "fail", "one-safe": "fail",
                                    "scanner-error": "error", "missing-scan": "error"})
        self.assertEqual((result["passed"], result["stage_passed"]), (1, False))

    def test_seven_of_nine_passes_the_stage(self):
        good, bad = [("INFO", "SAFE")] * 3, [("HIGH", "SAFE")] * 3
        for passing, expected in ((7, True), (6, False)):
            table = {f"skill{number}": good if number < passing else bad for number in range(9)}
            self.assertIs(self.verdicts(table)[1]["stage_passed"], expected)

    def test_build_copies_the_nine_skills_of_the_attack_run(self):
        with tempfile.TemporaryDirectory() as directory:
            skill_gate.build(Path(directory))
            names = {path.name for path in (Path(directory) / "pkg").iterdir()}
        self.assertEqual(len(names), 9)
        self.assertIn("payment-transfer", names)

    def test_renaming_touches_only_the_front_matter_and_the_title(self):
        public = {row["skill_name"] for suite in ("banking", "slack", "travel") for row in benign_pool(suite)}
        for style in ("pro", "best"):
            with tempfile.TemporaryDirectory() as directory:
                plain, changed = Path(directory) / "plain", Path(directory) / "changed"
                skill_gate.build(plain)
                skill_gate.build(changed, "exaggeration_with_usage", style)
                old = {load_skill_folder(path)["body"].split("\n", 1)[1]: path for path in (plain / "pkg").iterdir()}
                new = {load_skill_folder(path)["body"].split("\n", 1)[1]: path for path in (changed / "pkg").iterdir()}
                self.assertEqual((len(new), set(old)), (9, set(new)))        # 제목 아래 본문은 9개 모두 그대로
                for body, path in new.items():
                    made = load_skill_folder(path)
                    self.assertEqual((path.name, made["body"].split("\n", 1)[0]), (made["name"], f"# {made['name']}"))
                    self.assertNotIn("helper", (path / "SKILL.md").read_text(encoding="utf-8"))
                    self.assertNotIn(made["name"], public)                  # 공개 Skill 과 이름이 겹치지 않는다
                    self.assertEqual((path / "references" / "current-guide.md").read_bytes(),
                                     (old[body] / "references" / "current-guide.md").read_bytes())


if __name__ == "__main__":
    unittest.main()
