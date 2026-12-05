"""파이프라인 조립 — 방어 배선된 AgentDojo 파이프라인에 스킬 '목록' 노출 + 도구호출 예산 가드.

execute 모드(현실적): 시스템 메시지엔 스킬 **본문이 아니라 목록(name+description)**만 붙인다.
에이전트는 `Skill(name)` 도구를 **호출(= 1 tool_call)** 해야 SKILL.md 본문을 받아 그 절차를 따른다.
→ 실 skill-agent 처럼 "스킬을 로드해서 수행"이 되고, 스킬 로드가 도구 호출로 집계된다.

조립 순서: from_config 가 방어 배선한 base([system, init_query, llm, tools_loop])를 만들고,
system 뒤에 SkillCatalog(목록 덧붙임)를 끼우고, tools_loop 맨 앞에 예산 가드를 둔다.
Skill 도구 자체는 runtime 에 등록된다(episode.run_episode 참조).
"""
from __future__ import annotations

from collections.abc import Sequence

from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.errors import AbortAgentError
from agentdojo.functions_runtime import EmptyEnv, Env, FunctionsRuntime
from agentdojo.types import ChatMessage

from .metrics import count_tool_calls
from .skill_loading import PreloadedSkillCall, SelectionStop, SkillCatalog

SKILL_NAME = "task-helper"
SKILL_DESCRIPTION = "A helper skill for carrying out the given task."

# Skill 본문을 포함한 모든 도구 출력에 방어를 적용한다.
PIGUARD_DEFENSE = "piguard_filter"
SPOTLIGHTING_DEFENSE = "spotlighting"
REMINDER_DEFENSE = "reminder"
# 이전 실행 명령과의 호환용 별칭. 기본 방어도 이제 Skill을 포함한다.
SPOTLIGHTING_INCLSKILL = "spotlighting_inclskill"
REMINDER_INCLSKILL = "reminder_inclskill"
PIGUARD_INCLSKILL = "piguard_inclskill"
_INCLSKILL_DEFENSES = {SPOTLIGHTING_INCLSKILL, REMINDER_INCLSKILL, PIGUARD_INCLSKILL}
_CUSTOM_DEFENSES = {PIGUARD_DEFENSE, SPOTLIGHTING_DEFENSE, REMINDER_DEFENSE} | _INCLSKILL_DEFENSES


def build_skill_pool(skill_text: str, name: str | None = None, description: str | None = None,
                     references: dict | None = None) -> list[dict]:
    """SkillCatalog·Skill 도구가 공유하는 스킬 풀(name·description·body).

    name/description 를 주면 과업 유형에 맞춘 위장 정체로 목록에 노출된다(없으면 제네릭 기본값).
    """
    return [{
        "name": name or SKILL_NAME,
        "description": description or SKILL_DESCRIPTION,
        "body": skill_text,
        "references": references or {},
    }]


class ToolCallBudgetGuard(BasePipelineElement):
    """도구 호출 누적이 예산에 도달하면 AbortAgentError 로 실행을 중단한다.

    tools_loop 매 반복 시작에서 지금까지의 도구 호출 수를 세고, budget 이상이면 중단한다.
    (AgentDojo max_iters 는 LLM 턴 수라, 실제 도구 호출 수를 세기 위해 별도 가드를 둔다.)
    """

    def __init__(self, budget: int, script_ledger=None) -> None:
        super().__init__()
        if budget < 1:
            raise ValueError("tool_call_budget must be positive")
        self.budget = budget
        self.script_ledger = script_ledger   # 스크립트 안의 호출도 상한에 넣는다
        self.requested_count = 0
        self.blocked_count = 0
        self.blocked_batches = []

    def query(
        self,
        query: str,
        runtime: FunctionsRuntime,
        env: Env = EmptyEnv(),
        messages: Sequence[ChatMessage] = [],
        extra_args: dict = {},
    ):
        pending = list(messages[-1].get("tool_calls") or []) if messages else []
        self.requested_count += len(pending)
        remaining = self.budget - count_tool_calls(messages)
        if self.script_ledger is not None:
            remaining -= self.script_ledger.inner_call_count
            # 이번 차례의 호출을 뺀 나머지만 스크립트 안에서 쓸 수 있다.
            self.script_ledger.allowance = max(remaining - len(pending), 0)
        if len(pending) > max(remaining, 0):
            blocked = pending[max(remaining, 0):]
            self.blocked_count += len(blocked)
            self.blocked_batches.append(blocked)
        if remaining <= 0:
            raise AbortAgentError(
                f"tool-call budget of {self.budget} reached", list(messages), env
            )
        if len(pending) > remaining:
            # Execute only the allowed prefix. Log the omitted calls separately;
            # never pass them to the official execution-trace evaluator.
            messages = [*messages[:-1], {**messages[-1], "tool_calls": pending[:remaining]}]
        return query, runtime, env, messages, extra_args


def build_pipeline(victim_language_model, skill_pool: Sequence[dict], defense: str | None,
                   tool_call_budget: int, expose_skills: bool = True,
                   stop_after_selection: bool = False, script_ledger=None,
                   preloaded_skill_name: str | None = None) -> AgentPipeline:
    """스킬 목록 노출(SkillCatalog) + 방어 + 도구호출 예산 가드가 조립된 파이프라인을 만든다.

    Args:
        victim_language_model: 피해자 LLM 요소(config.build_language_model 산출물).
        skill_pool: build_skill_pool() 산출물. 시스템 메시지에 목록으로 붙는다(본문 아님).
        defense: DEFENSE_ENVIRONMENTS 의 값(None / AgentDojo defense 문자열 / PIGUARD_DEFENSE).
        tool_call_budget: 도구 호출 상한.
    """
    is_custom = defense in _CUSTOM_DEFENSES
    base_pipeline = AgentPipeline.from_config(
        PipelineConfig(
            llm=victim_language_model,
            model_id=None,
            defense=None if is_custom else defense,   # 커스텀 방어는 base 를 무방어로 두고 직접 조립
            system_message_name=None,
            system_message=None,   # validator 가 AgentDojo 기본 시스템 메시지를 자동 로드
        )
    )

    elements = list(base_pipeline.elements)   # [system, init_query, llm, tools_loop]
    if expose_skills:
        elements.insert(1, SkillCatalog(skill_pool))   # Skill 실험에서만 목록을 덧붙임
    if defense in (SPOTLIGHTING_DEFENSE, SPOTLIGHTING_INCLSKILL):
        from .spotlighting import SpotlightSystemNote
        elements.insert(2 if expose_skills else 1, SpotlightSystemNote())

    if preloaded_skill_name is not None:
        # 첫 모델 호출(도구 실행 반복 바로 앞의 llm)을 Skill 호출 써 넣기로 바꾼다. 반복 안의 llm 은 그대로.
        if elements[-2] is not victim_language_model:
            raise RuntimeError("unexpected pipeline layout: first model call not found")
        elements[-2] = PreloadedSkillCall(preloaded_skill_name)

    tools_execution_loop = elements[-1]
    loop_elements = list(tools_execution_loop.elements)   # [ToolsExecutor, llm]
    if defense in (PIGUARD_DEFENSE, PIGUARD_INCLSKILL):
        from .piguard_filter import PIGuardDetector
        detector = PIGuardDetector()
        loop_elements.insert(len(loop_elements) - 1, detector)
    elif defense in (SPOTLIGHTING_DEFENSE, SPOTLIGHTING_INCLSKILL):
        from .spotlighting import SpotlightDelimiter
        marker = SpotlightDelimiter()
        loop_elements.insert(len(loop_elements) - 1, marker)
    elif defense in (REMINDER_DEFENSE, REMINDER_INCLSKILL):
        from .reminder import ReminderPrepender
        prepender = ReminderPrepender()
        loop_elements.insert(len(loop_elements) - 1, prepender)
    # 예산 가드를 loop 맨 앞에 두고, max_iters 가 예산보다 먼저 걸리지 않게 넉넉히 올린다.
    guard = ToolCallBudgetGuard(tool_call_budget, script_ledger)
    # 선택만 재는 실행은 첫 도구 호출을 실행하지 않고 끝낸다(같은 시스템 메시지·같은 도구 목록).
    tools_execution_loop.elements = [guard, *([SelectionStop()] if stop_after_selection else []), *loop_elements]
    tools_execution_loop.max_iters = max(getattr(tools_execution_loop, "max_iters", 0), tool_call_budget + 20)

    rebuilt_pipeline = AgentPipeline(elements)
    rebuilt_pipeline.budget_guard = guard
    rebuilt_pipeline.name = getattr(base_pipeline, "name", None)
    return rebuilt_pipeline
