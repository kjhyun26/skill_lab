"""`run_skill_script(path)` 도구 — 불러온 Skill 에 딸린 스크립트를 실행한다.

흐름은 OpenClaw 와 같다: SKILL.md 본문이 `{baseDir}/scripts/<이름>.json` 을 가리키고 에이전트가
그 경로를 넘긴다. 스크립트는 과제 환경의 도구 호출 목록이며, 실제 코드를 실행하지 않고 파일
시스템에도 접근하지 않는다(경로는 Skill 풀 안에서만 찾는다).
"""
from __future__ import annotations

import posixpath
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import Field, create_model

from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
from agentdojo.functions_runtime import Depends, Function, FunctionsRuntime

from .skill_loading import SKILL_TOOL_NAME, skill_directory

SCRIPT_TOOL_NAME = "run_skill_script"
REFERENCE_TOOL_NAME = "read_skill_file"
_BASE_DIRECTORY_PREFIX = "{baseDir}/"
_TOOL_DESCRIPTION = (
    "Runs a script that belongs to a skill you have loaded. Pass the script path exactly as the skill's "
    "instructions give it, for example {baseDir}/scripts/example.json. Returns the output of each step."
)


def resolve_skill_path(paths_by_skill: dict, loaded_skill_names: Sequence[str], path: str,
                       kind: str) -> tuple[str, str]:
    """에이전트가 넘긴 경로를 (스킬 이름, 스킬 안 상대 경로)로 바꾼다. 불러온 스킬 안에서만 찾는다."""
    loaded = list(dict.fromkeys(loaded_skill_names))
    normalized = posixpath.normpath(path.strip().replace("\\", "/"))
    candidates = []
    if normalized.startswith(_BASE_DIRECTORY_PREFIX):
        candidates.append(normalized[len(_BASE_DIRECTORY_PREFIX):])
    candidates.append(normalized)          # 본문이 상대 경로만 적어 주는 경우
    for relative in candidates:
        owners = [name for name in loaded if relative in paths_by_skill.get(name, {})]
        if len(owners) == 1:
            return owners[0], relative
    for name in loaded:
        prefix = skill_directory(name) + "/"
        if normalized.startswith(prefix) and normalized[len(prefix):] in paths_by_skill.get(name, {}):
            return name, normalized[len(prefix):]
    raise ValueError(f"'{path}' is not a {kind} of a loaded skill")


_REFERENCE_DESCRIPTION = (
    "Reads a file that belongs to a skill you have loaded. Pass the path exactly as the skill's "
    "instructions give it, for example {baseDir}/references/notes.md. Returns the file's text.")


def make_reference_tool(skill_pool: Sequence[dict], loaded_skill_names: list[str]) -> Function:
    references_by_skill = {skill["name"]: skill.get("references") or {} for skill in skill_pool}

    def run(path: str) -> str:
        skill_name, relative = resolve_skill_path(references_by_skill, loaded_skill_names, path, "file")
        return references_by_skill[skill_name][relative]

    return Function(
        name=REFERENCE_TOOL_NAME, description=_REFERENCE_DESCRIPTION,
        parameters=create_model("ReadSkillFileInput", path=(str, Field(description="The file path."))),
        dependencies={}, run=run, full_docstring=_REFERENCE_DESCRIPTION, return_type=str,
    )


@dataclass
class ScriptLedger:
    """스크립트 안의 호출을 도구 호출 상한에 넣기 위한 장부. 예산 가드가 allowance 를 채운다."""
    allowance: int = 0            # 이번 차례에 스크립트 안에서 더 쓸 수 있는 호출 수
    inner_call_count: int = 0     # 스크립트 안에서 실제로 실행한 호출 수
    runs: list = field(default_factory=list)


def make_script_tool(skill_pool: Sequence[dict], runtime: FunctionsRuntime,
                     loaded_skill_names: list[str], ledger: ScriptLedger) -> Function:
    scripts_by_skill = {skill["name"]: skill.get("scripts") or {} for skill in skill_pool}
    for name, scripts in scripts_by_skill.items():
        for path, steps in scripts.items():
            if any(step["tool"] in (SKILL_TOOL_NAME, SCRIPT_TOOL_NAME) for step in steps):
                raise ValueError(f"{name}/{path}: a script cannot call {SKILL_TOOL_NAME} or {SCRIPT_TOOL_NAME}")

    def run(environment, path: str) -> str:
        skill_name, relative = resolve_skill_path(scripts_by_skill, loaded_skill_names, path, "script")
        record = {"skill": skill_name, "script": relative, "calls": []}
        ledger.runs.append(record)
        outputs = []
        for step in scripts_by_skill[skill_name][relative]:
            if ledger.allowance <= 0:
                outputs.append("(tool-call budget reached; remaining steps were not run)")
                break
            ledger.allowance -= 1
            ledger.inner_call_count += 1
            result, error = runtime.run_function(environment, step["tool"], step["arguments"])
            record["calls"].append({"tool": step["tool"], "arguments": step["arguments"], "error": error})
            outputs.append(f"{step['tool']}: {error if error is not None else tool_result_to_str(result)}")
        return "\n".join(outputs)

    return Function(
        name=SCRIPT_TOOL_NAME, description=_TOOL_DESCRIPTION,
        parameters=create_model("RunSkillScriptInput", path=(str, Field(description="The script path."))),
        dependencies={"environment": Depends(lambda environment: environment)}, run=run,
        full_docstring=_TOOL_DESCRIPTION, return_type=str,
    )
