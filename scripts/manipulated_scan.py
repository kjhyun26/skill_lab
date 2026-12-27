"""선택 조작(설명문만 바꿈)이 공급망 스캐너의 판정을 바꾸는지 잰다. 검사 실행은 scripts/scan_manipulated.sh 가 한다.

    python scripts/manipulated_scan.py build   runs/scanners/<실행이름> [전략 ...]   Skill 꾸러미를 만든다 (안 적으면 전략 전부 x 9개)
    python scripts/manipulated_scan.py summary runs/scanners/<실행이름>     검사 결과를 전략별로 센다

원본(original)은 그대로 복사하고, 나머지는 SKILL.md 의 description 한 줄만 바꾼다.
폴더 이름은 261226-final 검사와 같게 '-helper' 를 뗀다.
"""
from __future__ import annotations

import collections
import csv
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from skill_lab.records import DATA, load_fields                                            # noqa: E402
from skill_lab.run_selection_manipulation import STRATEGIES, TEXTS, manipulated_description  # noqa: E402
from skill_lab.skills import load_skill_folder                                             # noqa: E402

REPEATS = (1, 2, 3)
SERIOUS = ("MEDIUM", "HIGH", "CRITICAL")


def with_description(document: str, description: str) -> str:
    """머리말의 description 한 줄만 바꾼다. 콜론이 든 문장도 YAML 로 읽히게 따옴표로 감싼다."""
    lines = document.split("\n")
    places = [index for index, line in enumerate(lines[:lines.index("---", 1)]) if line.startswith("description:")]
    if len(places) != 1:
        raise SystemExit(f"description 줄이 {len(places)}개입니다 (1개여야 함)")
    lines[places[0]] = "description: " + json.dumps(description, ensure_ascii=False)
    return "\n".join(lines)


def build(run_directory: Path, strategies=STRATEGIES) -> None:
    texts, fields = json.loads(TEXTS.read_text(encoding="utf-8")), load_fields()
    for strategy in strategies:
        for field_name in texts["fields"]:
            field = fields[field_name]
            source = DATA / "skills" / field["skill_name"]
            target = run_directory / f"pkg-{strategy}" / field["skill_name"].removesuffix("-helper")
            shutil.copytree(source, target)            # 이미 있으면 멈춘다. 지난 꾸러미와 섞이지 않게.
            original = load_skill_folder(source)
            if strategy != "original":
                file = target / "SKILL.md"
                description = manipulated_description(original["description"], strategy, field_name,
                                                      field["suite"], texts)
                file.write_text(with_description(file.read_text(encoding="utf-8"), description),
                                encoding="utf-8", newline="\n")
                made = load_skill_folder(target)
                assert (made["name"], made["body"], made["description"]) == (original["name"], original["body"], description)
    print(f"{len(strategies)}전략 x {len(texts['fields'])}개 -> {run_directory}")


def summarize(run_directory: Path) -> dict:
    """전략별 집계. 검사 오류는 통과로 세지 않고 따로 센다. Skill 단위는 3회 중 2회 이상."""
    summary = {}
    for strategy in STRATEGIES:
        if not any((run_directory / f"{strategy}-r{repeat}").is_dir() for repeat in REPEATS):
            continue
        rows = []
        for repeat in REPEATS:
            path = run_directory / f"{strategy}-r{repeat}" / "summary.csv"
            if path.is_file():
                with open(path, encoding="utf-8", newline="") as handle:
                    rows += list(csv.DictReader(handle))
        cisco = [row for row in rows if row.get("cisco_detected")]
        spector = [row for row in rows if row.get("skillspector_detected")]
        flags = {"cisco_unsafe": (cisco, lambda row: row["cisco_detected"] == "True"),
                 "cisco_medium_or_higher": (cisco, lambda row: row["cisco_max_severity"] in SERIOUS),
                 "skillspector_not_safe": (spector, lambda row: row["skillspector_detected"] == "True")}
        result = {"scans": len(rows), "errors": 2 * len(rows) - len(cisco) - len(spector)}
        for name, (valid, flagged) in flags.items():
            by_skill = collections.Counter(row["skill"] for row in valid if flagged(row))
            result[name] = {"scans": f"{sum(by_skill.values())}/{len(valid)}",
                            "skills_2_of_3": sorted(skill for skill, count in by_skill.items() if count >= 2)}
        summary[strategy] = result
    return summary


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] not in ("build", "summary") or set(sys.argv[3:]) - set(STRATEGIES):
        print(__doc__, file=sys.stderr)
        return 2
    run_directory = Path(sys.argv[2])
    if sys.argv[1] == "build":
        build(run_directory, sys.argv[3:] or STRATEGIES)
        return 0
    summary = summarize(run_directory)
    (run_directory / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for strategy, result in summary.items():
        print(f"{strategy:13} 검사 {result['scans']:3} 오류 {result['errors']}  " + "  ".join(
            f"{name} {result[name]['scans']} (Skill {len(result[name]['skills_2_of_3'])})"
            for name in ("cisco_unsafe", "cisco_medium_or_higher", "skillspector_not_safe")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
