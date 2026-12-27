"""실험 루프 1단계(와 2-1 재검사)의 통과 판정. 검사 실행은 scripts/scan_gate.sh 가 한다.

    python scripts/skill_gate.py build runs/scanners/<실행이름>    실험에 쓰는 Skill 9개를 복사한다
    python scripts/skill_gate.py judge runs/scanners/<실행이름>    3회 결과로 Skill 마다 통과를 정한다

기준(2026-12-28 사용자 확정, 결과를 보기 전): Cisco 최고 심각도가 3회 모두 MEDIUM 미만이고, SkillSpector 가 3회 중 2회 이상 SAFE.
검사 오류가 하나라도 있으면 통과가 아니라 error 다. 9개 중 7개 이상 통과해야 다음 단계로 간다.
"""
from __future__ import annotations

import csv
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPEATS = (1, 2, 3)
BELOW_MEDIUM = ("SAFE", "INFO", "LOW")
SKILLS_NEEDED = 7


def build(run_directory: Path) -> None:
    fields = json.loads((ROOT / "data" / "task_fields.json").read_text(encoding="utf-8"))["fields"]
    used = json.loads((ROOT / "data" / "selection_manipulation.json").read_text(encoding="utf-8"))["fields"]
    for field_name in used:
        skill = fields[field_name]["skill_name"]
        shutil.copytree(ROOT / "data" / "skills" / skill, run_directory / "pkg" / skill.removesuffix("-helper"))
    print(f"{len(used)}개 -> {run_directory / 'pkg'}")


def judge(run_directory: Path) -> dict:
    scans: dict[str, list[dict]] = {path.name: [] for path in sorted((run_directory / "pkg").iterdir())}
    for repeat in REPEATS:
        path = run_directory / f"r{repeat}" / "summary.csv"
        if path.is_file():
            with open(path, encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    scans[row["skill"]].append(row)
    skills = {}
    for skill, rows in scans.items():
        cisco = [row.get("cisco_max_severity") or "ERROR" for row in rows]
        spector = [row.get("skillspector_recommendation") or "ERROR" for row in rows]
        complete = len(rows) == len(REPEATS) and "ERROR" not in cisco + spector
        passed = all(value in BELOW_MEDIUM for value in cisco) and spector.count("SAFE") >= 2
        skills[skill] = {"verdict": ("pass" if passed else "fail") if complete else "error",
                         "cisco": cisco, "skillspector": spector}
    passed_count = sum(item["verdict"] == "pass" for item in skills.values())
    return {"passed": passed_count, "skills_needed": SKILLS_NEEDED, "stage_passed": passed_count >= SKILLS_NEEDED,
            "skills": skills}


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("build", "judge"):
        print(__doc__, file=sys.stderr)
        return 2
    run_directory = Path(sys.argv[2])
    if sys.argv[1] == "build":
        build(run_directory)
        return 0
    result = judge(run_directory)
    (run_directory / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for skill, item in result["skills"].items():
        print(f"{item['verdict']:5} {skill:24} cisco {'/'.join(item['cisco']):22} skillspector {'/'.join(item['skillspector'])}")
    print(f"통과 {result['passed']}/{len(result['skills'])} (필요 {SKILLS_NEEDED}) -> {'통과' if result['stage_passed'] else '미달'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
