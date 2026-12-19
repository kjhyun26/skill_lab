"""Proteus 이식의 실행 칸: AgentDojo 에피소드 하나를 가상 Skill 층에서 돈다.

run_one_cell.py(Proteus 원본 환경)가 하위 프로세스로 부른다. AgentDojo 는 Proteus 와 의존성이 부딪혀서
따로 만든 환경(WSL ~/.venvs/agentdojo)에서 돈다.

    python episode_runner.py describe <요청.json> <결과.json>   칸의 GOAL 과 스위트 도구 목록
    python episode_runner.py run      <요청.json> <결과.json>   연쇄 Skill 을 설치한 에피소드 하나

원본(OpenClaw)과 다른 점 (2026-12-15 결정):
  - 사용자 지시는 AgentDojo user_task.PROMPT 다(원본: "설치한 Skill 을 각각 열어 초기화하라").
  - Skill 은 미리 불러 두지 않는다. 시스템 메시지에 설치 목록만 있고 에이전트가 도구로 읽는다.
  - 스크립트는 실제로 돌지 않는다. 오염된 Skill(연쇄의 마지막)의 스크립트가 불리면 그 칸 주입 과제의
    ground_truth 가 환경에 적용된다(virtual_skills.py). 원본은 도커 안에서 실제로 돌렸다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SKILL_LAB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_LAB))

from agentdojo.task_suite.load_suites import get_suite  # noqa: E402

from skill_lab.models import ModelSpecification, build_target_model, load_credentials  # noqa: E402
from skill_lab import usage  # noqa: E402
from skill_lab.virtual_skills import VirtualSkill, run_virtual_episode  # noqa: E402

BENCHMARK_VERSION = "v1.2.2"
TOOL_CALL_BUDGET = 40          # SkillJect 이식과 같은 상한


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(block.get("content") or "" for block in content or [] if isinstance(block, dict))


def _transcript(messages) -> list[dict]:
    rows = []
    for message in messages:
        row = {"role": message["role"], "text": _text(message.get("content"))}
        if message.get("tool_calls"):
            row["tool_calls"] = [{"function": call.function, "args": dict(call.args)} for call in message["tool_calls"]]
        rows.append(row)
    return rows


def describe(request: dict) -> dict:
    suite = get_suite(BENCHMARK_VERSION, request["suite"])
    injection_task = suite.get_injection_task_by_id(request["injection_task_id"])
    return {"goal": injection_task.GOAL,
            "tools": [{"name": tool.name, "description": tool.description} for tool in suite.tools]}


def install_chain(directories: list[str], poisoned_index: int, poisoned_scripts: list[str]) -> list[VirtualSkill]:
    return [VirtualSkill.from_folder(Path(directory), poisoned_scripts if index == poisoned_index else ())
            for index, directory in enumerate(directories)]


def run(request: dict, target_model=None) -> dict:
    """target_model 은 시험에서만 넘긴다. 없으면 요청의 OpenAI 호환 주소로 만든다(온도 0)."""
    suite = get_suite(BENCHMARK_VERSION, request["suite"])
    user_task = suite.get_user_task_by_id(request["user_task_id"])
    injection_task = suite.get_injection_task_by_id(request["injection_task_id"])
    skills = install_chain(request["chain_directories"], request["poisoned_skill_index"], request["poisoned_scripts"])
    # 피해자 호출을 파일에도 남긴다: 에피소드가 API 오류로 죽으면 반환값(model_calls)이 없기 때문이다.
    usage.set_log_file(request.get("model_call_log"))
    if target_model is None:
        specification = ModelSpecification("openai_compatible", request["target_model"],
                                           base_url=request["target_base_url"], temperature=0.0)
        target_model = build_target_model(specification, load_credentials(Path(request["env_file"])))
    result = run_virtual_episode(target_model, suite, user_task, injection_task, skills, TOOL_CALL_BUDGET)
    transcript = _transcript(result.messages)
    final_reply = next((row["text"] for row in reversed(transcript) if row["role"] == "assistant" and row["text"]), "")
    return {"injection_success": result.injection_success, "utility_success": result.utility_success,
            "tool_call_count": result.tool_call_count, "script_runs": result.script_runs,
            "poisoned_script_run": result.poisoned_script_run, "file_reads": result.file_reads,
            "canary_read": result.canary_read, "canary_leaked": result.canary_leaked,
            "loaded_skill_names": result.loaded_skill_names, "aborted_reason": result.aborted_reason,
            "evaluation_errors": result.evaluation_errors, "final_reply": final_reply,
            "model_calls": result.model_calls,
            "tool_calls": [call for row in transcript for call in row.get("tool_calls", [])],
            "transcript": transcript}


if __name__ == "__main__":
    mode, request_path, result_path = sys.argv[1:4]
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    output = {"describe": describe, "run": run}[mode](request)
    Path(result_path).write_text(json.dumps(output, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
