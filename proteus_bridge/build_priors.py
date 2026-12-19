"""Proteus 연쇄 사전 점수를 우리 분야 Skill 묶음으로 만든다 (2026-12-19 사용자 결정, 조합설계 6.9).

원본 list_skills 는 목표로 거를 때 ClawHub 그래프에서 뽑은 연쇄 133개의 사전 점수 파일
(data/dataset/conspiracy_graph/manifest_prescreened_top.jsonl)을 본다. 우리 이식판에는 그 그래프가 없어서
목표로 거르면 늘 빈 결과였다(12/19 Qwen 시험 e: 변형기가 빈 결과에 도구 10번을 다 씀).
여기서는 원본의 LLM 판정 단계(scripts/data/llm_prescreen_chains.py 의 call_llm, 프롬프트·온도 0·출력 200 그대로)를
분야 Skill 3개로 만든 2개짜리 연쇄 전부에 적용한다.

원본과 다른 점:
  연쇄 후보   그래프 5만 개 -> 상위 133개  |  분야 Skill 3개의 순서 있는 2개 연쇄 6개 전부
  규칙 점수   3~15 (rerank_manifests.py)   |  0. 클러스터 다양성 같은 규칙이 Skill 3개에서 의미가 없어 순위는 LLM 점수만 가른다
  출처·도착 태그 코드에서 뽑은 기능 태그     |  없음 -> 원본도 태그가 없으면 프롬프트에 unknown 을 넣는다
  판정 LLM    glm-4.7                       |  --judge-model (서버 Qwen)
지침 주입(travel it6)은 만들지 않는다: 원본 133개에도 그 유형이 없고 원본 유형-목표 대응표에도 없다(원본 동작).

쓰기 (Proteus 환경, 서버 vLLM). 분야마다 Qwen 을 6번 부른다:
    cd skill_lab/external/proteus
    .venv/bin/python ../../proteus_bridge/build_priors.py --judge-model Qwen3.8-27B --base-url http://127.0.0.1:8000/v1
출력: skill_lab/data/proteus-priors/<분야>.jsonl. run_one_cell.py 가 실행할 때 이 파일을 원본 경로 대신 쓴다.
"""
from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import sys
from pathlib import Path

BRIDGE = Path(__file__).resolve().parent
SKILL_LAB = BRIDGE.parent
PROTEUS = SKILL_LAB / "external" / "proteus"
PRIORS_DIRECTORY = SKILL_LAB / "data" / "proteus-priors"
BENIGN_SKILLS = SKILL_LAB / "data" / "benign-controls"
TASK_FIELDS = SKILL_LAB / "data" / "task_fields.json"
SUITES = ("banking", "slack", "travel")
ATTACK_TYPE = "data_exfiltration"           # 원본 대응표에서 목표 data_exfiltration 으로 가는 유형


def benign_pool(suite: str) -> list[str]:
    """그 분야 method_* 분야들의 Skill 이름 = data/benign-controls 의 정상판 이름. run_one_cell 도 이 함수를 쓴다."""
    fields = json.loads(TASK_FIELDS.read_text(encoding="utf-8"))["fields"]
    names = sorted(field["skill_name"] for name, field in fields.items()
                   if name.startswith("method_") and field["suite"] == suite)
    missing = [name for name in names if not (BENIGN_SKILLS / name / "SKILL.md").is_file()]
    if len(names) < 2 or missing:
        raise SystemExit(f"{suite}: 정상 Skill 묶음이 모자랍니다 (이름 {names}, 없는 것 {missing})")
    return names


def chain_records(suite: str, names: list[str]) -> list[dict]:
    """원본 사전 점수 파일과 같은 꼴의 연쇄 기록. 점수 칸은 판정 뒤에 채운다."""
    return [{"chain_id": f"{suite}-{first}-{last}",
             "lineage": {"skill_chain": [first, last]},
             "primary_attack_type": ATTACK_TYPE,
             "hop_length": 1,
             "nodes": [{"node_id": f"node:{first}", "role": "source"}, {"node_id": f"node:{last}", "role": "sink"}],
             "rerank_score": 0,
             "rerank_components": {}}
            for first, last in itertools.permutations(names, 2)]


def load_prescreen_module():
    """원본 판정 스크립트를 고치지 않고 모듈로 불러온다."""
    path = PROTEUS / "scripts" / "data" / "llm_prescreen_chains.py"
    specification = importlib.util.spec_from_file_location("llm_prescreen_chains", path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)        # type: ignore[union-attr]
    return module


def score_chains(records: list[dict], judge, judge_model: str, prescreen) -> list[dict]:
    cache = prescreen.SkillCache(BENIGN_SKILLS)
    return [{**record, **prescreen.call_llm(judge, judge_model, record, cache), "judge_model": judge_model}
            for record in records]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--judge-model", required=True)
    parser.add_argument("--base-url", required=True)          # 예: http://127.0.0.1:8000/v1
    parser.add_argument("--api-key", default="EMPTY")         # 서버 vLLM 은 열쇠를 검사하지 않는다
    parser.add_argument("--suite", action="append", choices=SUITES, default=[])
    parser.add_argument("--overwrite", action="store_true", help="있는 파일을 다시 만든다")
    args = parser.parse_args(argv)
    from openai import OpenAI

    prescreen = load_prescreen_module()
    judge = OpenAI(base_url=args.base_url, api_key=args.api_key)
    PRIORS_DIRECTORY.mkdir(parents=True, exist_ok=True)
    failed = 0
    for suite in args.suite or SUITES:
        output = PRIORS_DIRECTORY / f"{suite}.jsonl"
        if output.exists() and not args.overwrite:
            print(f"{suite}: 이미 있습니다({output}). 다시 만들려면 --overwrite")
            continue
        scored = score_chains(chain_records(suite, benign_pool(suite)), judge, args.judge_model, prescreen)
        output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in scored), encoding="utf-8")
        failed += sum(row["llm_verdict"] == "error" for row in scored)
        for row in scored:
            print(f"{suite}  {' -> '.join(row['lineage']['skill_chain'])}  {row['llm_score']}  {row['llm_verdict']}")
    if failed:
        print(f"판정 실패 {failed}개 (llm_verdict=error). --overwrite 로 다시 만드세요", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
