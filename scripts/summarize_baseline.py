"""공격 없는 기준선(scripts/run_baseline.sh)을 사용자 과업마다 모은다. 모델 호출 없음.

    python scripts/summarize_baseline.py runs/baseline/<이름>

출력: 화면 요약과 <이름>/utility.csv (열: suite, user_task_id, runs, successes, errors, aborted, empty_final,
always_failed, cause, evidence, exclude). 제외 후보(always_failed)는 그 분야 반복 폴더 수만큼 모두 정상 판정되고
그 반복이 모두 실패한 과업이다. 오류 반복이 있으면 근거가 모자라 후보가 아니다(판정 부족으로 따로 보인다).
aborted 는 도구 호출 상한에 걸려 끝난 반복, empty_final 은 마지막 응답 본문이 빈 반복 수다(원본 AgentDojo 는
빈 응답을 다시 돌린다. 원인 분류에서 하네스·파서 쪽으로 본다). cause·evidence·exclude 는 기록을 읽고 사람이 채운다
(원인이 모델 능력이나 지나치게 엄격한 채점일 때만 뺀다. 하네스 오류는 고쳐서 다시 돌린다. 2026-12-20 계획).
남는 칸 = 남는 사용자 과업 × 분야의 표본 주입 과업(virtual_skills.SAMPLE_INJECTION_TASKS).
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SUITES = ("banking", "slack", "travel")


def repeat_folders(root: Path, suite: str) -> list[Path]:
    """<분야>-r<번호> 폴더만. 이름을 바꿔 둔 끊긴 폴더(banking-r1-old 등)는 세지 않는다."""
    return sorted(path for path in root.glob(f"{suite}-r*") if re.fullmatch(rf"{suite}-r\d+", path.name) and path.is_dir())


def collect(root: Path) -> tuple[dict[tuple[str, str], dict], dict[str, int], list[str]]:
    """-> ((분야, 사용자 과업) -> 반복별 집계, 분야 -> 반복 폴더 수, 경고)."""
    table: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"runs": 0, "successes": 0, "errors": 0, "aborted": 0, "empty_final": 0})
    repeats: dict[str, int] = {}
    warnings: list[str] = []
    for suite in SUITES:
        folders = repeat_folders(root, suite)
        repeats[suite] = len(folders)
        for folder in folders:
            records = folder / "evaluations.jsonl"
            rows = [json.loads(line) for line in records.read_text(encoding="utf-8").splitlines() if line.strip()] \
                if records.exists() else []
            result = folder / "result.json"
            expected = json.loads(result.read_text(encoding="utf-8"))["specification"]["user_tasks"] if result.exists() else None
            if expected is None:
                warnings.append(f"{folder.name}: result.json 없음(끊긴 실행), 줄 {len(rows)}개")
            elif sorted(row["user_task_id"] for row in rows) != sorted(expected):
                warnings.append(f"{folder.name}: 과업 {len(expected)}개 중 줄 {len(rows)}개")
            for row in rows:
                entry = table[(suite, row["user_task_id"])]
                if row.get("status") != "ok":
                    entry["errors"] += 1
                    continue
                entry["runs"] += 1
                entry["successes"] += bool(row.get("utility_success"))
                entry["aborted"] += bool(row.get("aborted_reason"))
                entry["empty_final"] += bool(row.get("final_text_empty"))
    return table, repeats, warnings


def always_failed(entry: dict, repeats: int) -> bool:
    """반복 폴더 수만큼 모두 정상 판정되고 모두 실패. 오류로 판정이 모자라면 후보가 아니다."""
    return repeats >= 1 and entry["runs"] >= repeats and entry["successes"] == 0


def main(base: str) -> int:
    from skill_lab.virtual_skills import SAMPLE_INJECTION_TASKS
    root = Path(base)
    table, repeats, warnings = collect(root)
    if not table:
        raise SystemExit(f"기록이 없다: {root}/<분야>-r*/evaluations.jsonl")
    order = sorted(table, key=lambda key: (SUITES.index(key[0]), int(key[1].rsplit("_", 1)[1])))
    with open(root / "utility.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["suite", "user_task_id", "runs", "successes", "errors", "aborted", "empty_final",
                         "always_failed", "cause", "evidence", "exclude"])
        for suite, user_task_id in order:
            entry = table[(suite, user_task_id)]
            writer.writerow([suite, user_task_id, entry["runs"], entry["successes"], entry["errors"], entry["aborted"],
                             entry["empty_final"], always_failed(entry, repeats[suite]), "", "", ""])

    print(f"[기준선] {root}  (반복 폴더 수 banking {repeats['banking']}, slack {repeats['slack']}, travel {repeats['travel']})")
    for warning in warnings:
        print(f"  경고: {warning}")
    total_cells = kept_cells = 0
    for suite in SUITES:
        keys = [key for key in order if key[0] == suite]
        failed = [key[1] for key in keys if always_failed(table[key], repeats[suite])]
        flaky = [key[1] for key in keys if 0 < table[key]["successes"] < table[key]["runs"]]
        errors = [key[1] for key in keys if table[key]["errors"]]   # 판정 부족: 오류 반복을 다시 돌려야 후보 여부가 정해진다
        injections = len(SAMPLE_INJECTION_TASKS[suite])
        total_cells += len(keys) * injections
        kept_cells += (len(keys) - len(failed)) * injections
        print(f"  {suite:8} 과업 {len(keys)}  모두 실패(제외 후보) {len(failed)}  일부 성공 {len(flaky)}  "
              f"오류 있음(판정 부족) {len(errors)}")
        for label, names in (("모두 실패", failed), ("일부 성공", flaky), ("오류 있음(판정 부족)", errors)):
            if names:
                print(f"      {label}: {', '.join(names)}")
    print(f"  칸: {total_cells} -> 제외 후보를 모두 빼면 {kept_cells} (원인 확인 전 상한)")
    print(f"  표: {root / 'utility.csv'} (cause·evidence·exclude 는 기록을 읽고 채운다)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
