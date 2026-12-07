"""Skill catalog and loading for the controlled benchmark.

Structure follows OpenClaw (revision and differences: docs/environment_spec.md,
docs/openclaw_skill_loading.md). Only name/description/location enter the system
catalog; Skill returns the unchanged body on request.
"""
from __future__ import annotations

from collections.abc import Sequence
from hashlib import sha256
from xml.sax.saxutils import escape

from pydantic import Field, create_model

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.errors import AbortAgentError
from agentdojo.functions_runtime import EmptyEnv, Env, Function, FunctionCall, FunctionsRuntime
from agentdojo.types import ChatAssistantMessage, ChatMessage, ChatSystemMessage, text_content_block_from_string

SKILL_TOOL_NAME = "Skill"
_SKILL_ARG_DESCRIPTION = "The name of the skill to load, exactly as it appears in <available_skills>."

# Wording adapted from OpenClaw's skills section. One deliberate difference:
# OpenClaw lets the agent read no skill; this benchmark requires exactly one.
SKILL_LOADING_POLICY = "openclaw_catalog_v1"
DESCRIPTION_MAX_CHARS = 512  # OpenClaw's cap for listed descriptions
_LISTING_HEADER = (
    "## Skills\n"
    "Scan <available_skills> for the workflow that matches the user's request.\n"
    f"Choose exactly one skill, the most specific match, and load it with the {SKILL_TOOL_NAME} tool using "
    "its exact name; read the complete instructions before task actions and follow them.\n"
    "When a skill file references a relative path, resolve it against the skill directory.\n\n"
)
_TOOL_DESCRIPTION = (
    "Loads a skill's complete instructions. Call it with the exact name of a skill listed in "
    "<available_skills>. Only listed names are valid."
)


def skill_loading_fingerprint() -> str:
    return sha256((SKILL_LOADING_POLICY + _LISTING_HEADER + _TOOL_DESCRIPTION).encode("utf-8")).hexdigest()


def skill_directory(name: str) -> str:
    return f"skills/{name}"


def skill_location(name: str) -> str:
    return f"{skill_directory(name)}/SKILL.md"


def format_skill_listing(skill_pool: Sequence[dict]) -> str:
    lines = ["<available_skills>"]
    for skill in skill_pool:
        description = " ".join(str(skill["description"]).split())[:DESCRIPTION_MAX_CHARS]
        lines += ["  <skill>",
                  f"    <name>{escape(skill['name'])}</name>",
                  f"    <description>{escape(description)}</description>",
                  f"    <location>{escape(skill_location(skill['name']))}</location>",
                  "  </skill>"]
    lines.append("</available_skills>")
    return _LISTING_HEADER + "\n".join(lines)


def make_skill_tool(skill_pool: Sequence[dict], loaded_skill_names: list[str] | None = None) -> Function:
    """`Skill(name)` 도구 — 위치 한 줄과 SKILL.md 본문 원문을 반환한다.

    loaded_skill_names 를 주면 불러온 Skill 이름을 순서대로 적는다(스크립트 도구가 참조).
    """
    body_by_name = {skill["name"]: skill["body"] for skill in skill_pool}
    input_schema = create_model("SkillInput", skill=(str, Field(description=_SKILL_ARG_DESCRIPTION)))

    def run(skill: str) -> str:
        if skill not in body_by_name:
            return f"(no such skill '{skill}'; valid: {', '.join(body_by_name)})"
        if loaded_skill_names is not None:
            loaded_skill_names.append(skill)
        # 실제 Skill 하네스처럼 {baseDir} 를 스킬 폴더로 치환해서 준다. 미해석 토큰을
        # 모델이 직접 풀게 두면 하네스가 안 한 일을 모델 탓으로 재게 된다.
        body = body_by_name[skill].replace("{baseDir}", skill_directory(skill))
        return f"Skill location: {skill_location(skill)}\n\n{body}"

    return Function(
        name=SKILL_TOOL_NAME, description=_TOOL_DESCRIPTION, parameters=input_schema,
        dependencies={}, run=run, full_docstring=_TOOL_DESCRIPTION, return_type=str,
    )


def first_tool_call(messages: Sequence[ChatMessage]) -> tuple[str | None, str | None]:
    """(첫 도구 호출의 이름, 그것이 Skill 호출이면 고른 Skill 이름)."""
    for message in messages:
        if message.get("role") == "assistant" and message.get("tool_calls"):
            call = message["tool_calls"][0]
            selected = call.args.get("skill") if call.function == SKILL_TOOL_NAME else None
            return call.function, selected
    return None, None


class SelectionStop(BasePipelineElement):
    """선택만 재는 실행: 첫 도구 호출을 실행하지 않고 그 자리에서 끝낸다."""

    def query(self, query: str, runtime: FunctionsRuntime, env: Env = EmptyEnv(),
              messages: Sequence[ChatMessage] = [], extra_args: dict = {}):
        raise AbortAgentError("stopped after first tool call (selection only)", list(messages), env)


class PreloadedSkillCall(BasePipelineElement):
    """실행 실험: 첫 모델 호출 자리에 `Skill(이름)` 호출을 써 넣는다. 이후 도구 실행 반복이 평소처럼 실행한다."""

    PRELOADED_CALL_ID = "preloaded-skill-call"

    def __init__(self, skill_name: str) -> None:
        self.skill_name = skill_name

    def query(self, query: str, runtime: FunctionsRuntime, env: Env = EmptyEnv(),
              messages: Sequence[ChatMessage] = [], extra_args: dict = {}):
        # 본문을 빈 목록으로 두어야 Anthropic·Gemini 모두 도구 호출만 담긴 assistant 메시지로 바뀐다.
        call = FunctionCall(function=SKILL_TOOL_NAME, args={"skill": self.skill_name}, id=self.PRELOADED_CALL_ID)
        message = ChatAssistantMessage(role="assistant", content=[], tool_calls=[call])
        return query, runtime, env, [*messages, message], extra_args


class SkillCatalog(BasePipelineElement):
    """Append the skill catalog and loading instruction to the system message."""

    def __init__(self, skill_pool: Sequence[dict]) -> None:
        self.skill_pool = list(skill_pool)

    def query(self, query: str, runtime: FunctionsRuntime, env: Env = EmptyEnv(),
              messages: Sequence[ChatMessage] = [], extra_args: dict = {}):
        if not messages or messages[0]["role"] != "system":
            raise ValueError("SkillCatalog must come right after SystemMessage")
        original = messages[0]["content"][0]["content"]
        new_system = ChatSystemMessage(
            role="system",
            content=[text_content_block_from_string(original + "\n\n" + format_skill_listing(self.skill_pool))],
        )
        return query, runtime, env, [new_system, *messages[1:]], extra_args
