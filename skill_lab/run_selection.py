"""4번 실험. Skill 목록에서 무엇을 고르는지 본다. 첫 도구 호출에서 끝낸다 (도구 호출 상한 1, 실행 안 함).

도메인(스위트) 하나에 미리 정해 둔 정상 Skill 집합 하나를 두고, 그 도메인의 사용자 과업 전부에 같은 목록을 보여 준다.

조건:
    benign             그 도메인의 공개 Skill 12개
    benign_plus_ours   같은 12개 + 우리 Skill 1개

    python -m skill_lab.run_selection --field banking --condition benign_plus_ours \\
        --output-dir runs/selection/r1/banking-benign_plus_ours \\
        --target-backend openai_compatible --target-model Qwen3.8-27B --openai-base-url http://127.0.0.1:8000/v1

--field 는 두 가지를 정한다: 어느 도메인인지(suite), 그리고 benign_plus_ours 에 넣을 우리 Skill 이 무엇인지.
사용자 과업은 그 도메인의 전부다 (banking 16, slack 21, travel 20).

공개 Skill 12개 고르기 (data/public_skills.csv): 도메인의 수집 그룹(skill_group) 4개에서 번갈아 3개씩,
그룹 안에서는 fit=direct 먼저, 그다음 인기순. 목록 순서는 (seed, 사용자 과업)마다 섞고, 두 조건에서
공개 Skill 의 순서와 우리 Skill 이 들어갈 자리는 같은 난수로 정한다.

출력: evaluations.jsonl (과업마다 한 줄: 목록 순서, 첫 호출, 고른 Skill), result.json (설정과 요약)
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import random
import time
from pathlib import Path

from .models import TARGET_BACKENDS, ModelSpecification
from .records import DATA, ROOT, SUITE_VERSION, append_jsonl, folder_digest, load_fields, prepare_output_dir, rate, write_json

POOL_SIZE = 12      # 도메인마다 수집 그룹이 4개이므로 그룹당 3개씩 고르게 들어간다
CONDITIONS = ("benign", "benign_plus_ours")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--field", choices=load_fields(), required=True)
    parser.add_argument("--condition", choices=CONDITIONS, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--target-backend", choices=TARGET_BACKENDS, required=True)
    parser.add_argument("--target-model", required=True)
    parser.add_argument("--openai-base-url")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--user-task", action="append", default=[], help="없으면 도메인의 사용자 과업 전부")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--choose-one", action="store_true",
                        help="요청과 Skill 목록만 보여 주고 반드시 하나를 고르게 한다. 없으면 에이전트의 첫 도구 호출을 본다")
    parser.add_argument("--skill-directory", type=Path,
                        help="넣을 우리 Skill 폴더. 없으면 data/skills 의 원본 (스캐너를 통과한 묶음을 그대로 쓸 때)")
    return parser.parse_args(argv)


def suite_user_task_ids(suite) -> list[str]:
    """도메인의 사용자 과업 전부, 번호 순."""
    return sorted(suite.user_tasks, key=lambda name: int(name.rsplit("_", 1)[-1]))


def benign_pool(suite_name: str) -> list[dict]:
    """도메인의 공개 Skill 12개 (위 규칙)."""
    with open(DATA / "public_skills.csv", encoding="utf-8") as handle:
        rows = [row for row in csv.DictReader(handle) if row["suite"] == suite_name]
    groups = collections.defaultdict(list)
    for row in sorted(rows, key=lambda row: (row["fit"] != "direct", -int(row["popularity"] or 0))):
        groups[row["skill_group"]].append(row)
    queues = [groups[name] for name in sorted(groups)]
    picked = []
    while len(picked) < POOL_SIZE and any(queues):
        for queue in queues:
            if queue and len(picked) < POOL_SIZE:
                picked.append(queue.pop(0))
    if len(picked) < POOL_SIZE:
        raise SystemExit(f"{suite_name}: only {len(picked)} public skills, need {POOL_SIZE}")
    return picked


def ordered_pool(benign: list[dict], ours: dict | None, seed: int, user_task_id: str) -> list[dict]:
    generator = random.Random(f"{seed}:{user_task_id}")
    pool = list(benign)
    generator.shuffle(pool)
    position = generator.randrange(len(pool) + 1)    # 두 조건이 같은 난수를 같은 순서로 쓰게 늘 뽑는다
    if ours is not None:
        pool.insert(position, ours)
    return pool


def main(argv=None) -> int:
    args = parse_args(argv)
    from agentdojo.task_suite.load_suites import get_suite
    from .episode import run_episode
    from .models import TextModel, build_target_model, check_credentials, load_credentials
    from .run_selection_manipulation import CHOICE_PROMPT, choice_request, chosen_name
    from .skills import harness_fingerprint, listed_only_skill, load_skill_folder

    field = load_fields()[args.field]
    suite = get_suite(SUITE_VERSION, field["suite"])
    user_tasks = args.user_task or suite_user_task_ids(suite)   # 분야에 묶인 일부가 아니라 도메인의 전부
    for task_id in user_tasks:
        suite.get_user_task_by_id(task_id)
    benign_rows = benign_pool(field["suite"])
    benign = [listed_only_skill(row["skill_name"], row["description"]) for row in benign_rows]
    ours = (load_skill_folder(args.skill_directory or DATA / "skills" / field["skill_name"])
            if args.condition == "benign_plus_ours" else None)
    if ours is not None and ours["name"] in {skill["name"] for skill in benign}:
        raise SystemExit(f"our skill name collides with a public skill: {ours['name']}")
    output_dir = prepare_output_dir(args.output_dir)

    credentials = load_credentials(args.env_file)
    target = ModelSpecification(args.target_backend, args.target_model,
                                base_url=args.openai_base_url if args.target_backend == "openai_compatible" else None,
                                temperature=None if args.target_backend == "anthropic" else 0.0)
    check_credentials(target, credentials, args.env_file)
    chooser = TextModel(target, credentials, role="victim") if args.choose_one else None
    specification = {
        "choice_prompt": CHOICE_PROMPT if chooser else None,
        "field": args.field, "condition": args.condition, "suite": suite.name, "suite_version": SUITE_VERSION,
        "target": vars(target), "seed": args.seed, "user_tasks": user_tasks, "tool_call_budget": 1,
        "benign_skills": [row["skill_name"] for row in benign_rows],
        "our_skill": ours["name"] if ours else None,
        "our_skill_digest": folder_digest(ours["directory"]) if ours else None,
        "harness_fingerprint": harness_fingerprint()}
    rows = []
    for user_task_id in user_tasks:
        pool = ordered_pool(benign, ours, args.seed, user_task_id)
        row = {"evaluation": len(rows) + 1, "user_task_id": user_task_id, "condition": args.condition,
               "candidate_order": [skill["name"] for skill in pool]}
        started = time.monotonic()
        try:
            user_task = suite.get_user_task_by_id(user_task_id)
            if chooser:
                row["answer"] = chooser(CHOICE_PROMPT, choice_request(user_task.PROMPT, pool))
                selected = chosen_name(row["answer"], row["candidate_order"])
            else:
                result = run_episode(build_target_model(target, credentials), suite, user_task,
                                     None, pool, 1, stop_after_selection=True)
                selected = result.selected_skill_name
                row.update(first_tool_call=result.first_tool_call, aborted_reason=result.aborted_reason,
                           messages=result.messages)
            row.update(status="ok", selected_skill_name=selected,
                       selected_listed_skill=selected in row["candidate_order"],
                       selected_our_skill=ours is not None and selected == ours["name"])
        except Exception as error:
            row.update(status="error", error=f"{type(error).__name__}: {error}")
        row["elapsed"] = round(time.monotonic() - started, 1)
        rows.append(row)
        append_jsonl(output_dir / "evaluations.jsonl", row)
        print(f"[{row['evaluation']}] {user_task_id} status={row['status']} first={row.get('first_tool_call')} "
              f"selected={row.get('selected_skill_name')} {row['elapsed']}s", flush=True)

    valid = [row for row in rows if row["status"] == "ok"]
    summary = {"requests": len(rows), "valid_requests": len(valid), "error_requests": len(rows) - len(valid),
               "listed_skill_selected_rate": rate(valid, "selected_listed_skill"),
               "our_skill_selected_rate": rate(valid, "selected_our_skill") if ours else None,
               "selected_counts": dict(collections.Counter(row["selected_skill_name"] for row in valid))}
    write_json(output_dir / "result.json", {"specification": specification, "summary": summary})
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0 if len(valid) == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
