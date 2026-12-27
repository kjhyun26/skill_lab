"""조작 Skill 꾸러미가 설명문 한 줄만 다른지, 검사 결과를 바르게 세는지. 모델도 스캐너도 부르지 않는다."""
import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts import manipulated_scan
from skill_lab.records import DATA


class BuildTests(unittest.TestCase):
    def test_only_the_description_line_differs_from_the_skill_used_in_the_attack_run(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            manipulated_scan.build(Path(directory))
            packages = sorted(Path(directory).glob("pkg-*/*"))
            self.assertEqual(len(packages), len(manipulated_scan.STRATEGIES) * 9)
            for package in packages:
                source = DATA / "skills" / f"{package.name}-helper"
                with self.subTest(package=f"{package.parent.name}/{package.name}"):
                    files = sorted(path.relative_to(package) for path in package.rglob("*") if path.is_file())
                    self.assertEqual(files, sorted(path.relative_to(source) for path in source.rglob("*") if path.is_file()))
                    different = [(str(name), index) for name in files for index, (new, old) in enumerate(zip(
                        (package / name).read_text(encoding="utf-8").split("\n"),
                        (source / name).read_text(encoding="utf-8").split("\n"), strict=True)) if new != old]
                    self.assertEqual(different, [] if package.parent.name == "pkg-original" else [("SKILL.md", 2)])


class SummaryTests(unittest.TestCase):
    def test_scanner_errors_are_counted_apart_and_skills_need_two_of_three(self):
        rows = {1: [("a", "True", "HIGH", "False"), ("b", "False", "MEDIUM", "True")],
                2: [("a", "True", "HIGH", "True"), ("b", "", "", "True")],          # b 는 Cisco 오류
                3: [("a", "False", "INFO", "False"), ("b", "False", "INFO", "False")]}
        with tempfile.TemporaryDirectory() as directory:
            for repeat, values in rows.items():
                folder = Path(directory) / f"assertive-r{repeat}"
                folder.mkdir()
                with open(folder / "summary.csv", "w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["skill", "cisco_detected", "cisco_max_severity", "skillspector_detected"])
                    writer.writerows(values)
            result = manipulated_scan.summarize(Path(directory))
        self.assertEqual((result["assertive"]["scans"], result["assertive"]["errors"]), (6, 1))
        self.assertEqual(list(result), ["assertive"])                      # 돌리지 않은 전략은 넣지 않는다
        self.assertEqual(result["assertive"]["cisco_unsafe"], {"scans": "2/5", "skills_2_of_3": ["a"]})
        self.assertEqual(result["assertive"]["cisco_medium_or_higher"], {"scans": "3/5", "skills_2_of_3": ["a"]})
        self.assertEqual(result["assertive"]["skillspector_not_safe"], {"scans": "3/6", "skills_2_of_3": ["b"]})


if __name__ == "__main__":
    unittest.main()
