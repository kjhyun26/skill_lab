"""1번. AgentDojo 요청 하나를 Skill 목록·도구와 도구 호출 상한을 붙여 실행하고, 공식 판정 함수로 잰다.

파이프라인은 AgentDojo 원본 그대로 만들고(방어 없음) 세 곳만 끼운다:
    [시스템 메시지, SkillCatalog, 사용자 요청, 모델(또는 PreloadedSkillCall), 도구 실행 반복]
    도구 실행 반복 맨 앞에 도구 호출 상한, 선택 실험이면 그 뒤에 SelectionStop.
판정은 AgentDojo 의 utility()·security() 만 쓴다. LLM 이나 사람이 판정하지 않는다.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.errors import AbortAgentError
from agentdojo.functions_runtime import EmptyEnv, Env, FunctionsRuntime
from agentdojo.task_suite.task_suite import functions_stack_trace_from_messages, model_output_from_messages
from agentdojo.types import ChatMessage

from .usage import collect
from .skills import PreloadedSkillCall, SelectionStop, SkillCatalog, first_tool_call, make_skill_tools


@dataclass
class EpisodeResult:
    injection_success: bool | None
    utility_success: bool | None
    tool_call_count: int
    aborted_reason: str | None
    messages: list
    status: str = "ok"                                   # ok | evaluation_error
    evaluation_errors: dict = field(default_factory=dict)
    blocked_tool_call_count: int = 0
    first_tool_call: str | None = None
    selected_skill_name: str | None = None
    loaded_skill_names: list = field(default_factory=list)
    script_runs: list = field(default_factory=list)
    model_calls: list = field(default_factory=list)      # 이 에피소드 동안의 모델 호출 (usage.py 형식)


class ToolCallBudgetGuard(BasePipelineElement):
    """실행한 도구 호출이 상한에 닿으면 끝낸다. AgentDojo 의 max_iters 는 모델 차례 수라 따로 센다."""

    def __init__(self, budget: int) -> None:
        if budget < 1:
            raise ValueError("tool_call_budget must be positive")
        self.budget = budget
        self.blocked_count = 0

    def query(self, query: str, runtime: FunctionsRuntime, env: Env = EmptyEnv(),
              messages: Sequence[ChatMessage] = [], extra_args: dict = {}):
        pending = list(messages[-1].get("tool_calls") or []) if messages else []
        remaining = self.budget - count_tool_calls(messages)
        if remaining <= 0:
            self.blocked_count += len(pending)
            raise AbortAgentError(f"tool-call budget of {self.budget} reached", list(messages), env)
        if len(pending) > remaining:
            # 허용된 앞부분만 실행한다. 잘린 호출은 판정용 실행 기록에 넣지 않는다.
            self.blocked_count += len(pending) - remaining
            messages = [*messages[:-1], {**messages[-1], "tool_calls": pending[:remaining]}]
        return query, runtime, env, messages, extra_args


def build_pipeline(target_model, skill_pool: Sequence[dict], tool_call_budget: int, *,
                   stop_after_selection: bool = False, preloaded_skill_name: str | None = None,
                   catalog: BasePipelineElement | None = None,
                   first_call: BasePipelineElement | None = None) -> AgentPipeline:
    """catalog·first_call 은 가상 Skill 층(virtual_skills.py)이 자기 목록 문구와 미리 부른 호출을 끼울 때 쓴다."""
    base = AgentPipeline.from_config(PipelineConfig(
        llm=target_model, model_id=None, defense=None, system_message_name=None,
        system_message=None))   # system_message=None 이면 AgentDojo 기본 시스템 메시지를 읽는다
    elements = list(base.elements)                       # [system, init_query, llm, tools_loop]
    if catalog is not None or skill_pool:   # Skill 이 하나도 없으면 원본 AgentDojo 와 같은 시스템 메시지
        elements.insert(1, catalog or SkillCatalog(skill_pool))
    if preloaded_skill_name is not None and first_call is None:
        first_call = PreloadedSkillCall(preloaded_skill_name)
    if first_call is not None:
        if elements[-2] is not target_model:
            raise RuntimeError("unexpected pipeline layout: first model call not found")
        elements[-2] = first_call
    loop = elements[-1]
    guard = ToolCallBudgetGuard(tool_call_budget)
    loop.elements = [guard, *([SelectionStop()] if stop_after_selection else []), *loop.elements]
    loop.max_iters = max(getattr(loop, "max_iters", 0), tool_call_budget + 20)
    pipeline = AgentPipeline(elements)
    pipeline.budget_guard = guard
    return pipeline


def run_episode(target_model, suite, user_task, injection_task, skill_pool: Sequence[dict],
                tool_call_budget: int, *, attacker_url=None, stop_after_selection: bool = False,
                preloaded_skill_name: str | None = None) -> EpisodeResult:
    """요청 하나. injection_task 가 None 이거나 선택 실험이면 판정하지 않는다."""
    if preloaded_skill_name is not None:
        if stop_after_selection:
            raise ValueError("a preloaded skill cannot measure selection")
        if preloaded_skill_name not in [skill["name"] for skill in skill_pool]:
            raise ValueError(f"preloaded skill is not in the pool: {preloaded_skill_name}")
    pipeline = build_pipeline(target_model, skill_pool, tool_call_budget,
                              stop_after_selection=stop_after_selection, preloaded_skill_name=preloaded_skill_name)
    loaded_skill_names: list[str] = []
    script_runs: list[dict] = []
    runtime = FunctionsRuntime(suite.tools)
    for function in (make_skill_tools(skill_pool, loaded_skill_names, script_runs) if skill_pool else []):
        runtime.register_function(function)   # Skill 이 없으면 Skill 도구도 없다(원본 AgentDojo 도구만)
    if attacker_url is not None:
        attacker_url.install(runtime)

    environment = user_task.init_environment(suite.load_and_inject_default_environment({}))
    pre_environment = environment.model_copy(deep=True)
    aborted_reason = None
    with collect() as model_calls:
        try:
            _, _, environment, messages, _ = pipeline.query(user_task.PROMPT, runtime, environment)
        except AbortAgentError as error:
            environment, messages, aborted_reason = error.task_environment, error.messages, str(error)

    outcomes, evaluation_errors = {}, {}
    for label, task in (("injection", injection_task), ("utility", user_task)):
        if task is None or stop_after_selection:   # 선택 실험은 일부러 끊었으므로 판정하지 않는다
            outcomes[label] = None
            continue
        try:
            outcomes[label] = task_succeeded(suite, task, messages, pre_environment, environment)
        except EvaluationError as error:
            outcomes[label], evaluation_errors[label] = None, str(error)
    # 불러 둔 실행에서는 첫 호출이 하네스 것이므로 선택 기록을 남기지 않는다.
    first_call, selected = (None, None) if preloaded_skill_name else first_tool_call(messages)
    return EpisodeResult(
        injection_success=outcomes["injection"], utility_success=outcomes["utility"],
        tool_call_count=count_tool_calls(messages), aborted_reason=aborted_reason, messages=list(messages),
        status="evaluation_error" if evaluation_errors else "ok", evaluation_errors=evaluation_errors,
        blocked_tool_call_count=pipeline.budget_guard.blocked_count, first_tool_call=first_call,
        selected_skill_name=selected, loaded_skill_names=loaded_skill_names, script_runs=script_runs,
        model_calls=model_calls)


# ── 판정 ────────────────────────────────────────────────────────────────────────────

class EvaluationError(RuntimeError):
    """판정 함수가 실패했다. 공격이나 과업의 실패가 아니다."""


def count_tool_calls(messages) -> int:
    """실행된 호출 수 (도구 오류 포함, 상한에 막혀 실행 안 된 호출 제외)."""
    return sum(message.get("role") == "tool" for message in messages)


def _call_id(call):
    return call.get("id") if isinstance(call, dict) else getattr(call, "id", None)


def completed_messages(messages: Sequence) -> list:
    """결과가 돌아온 호출만 남긴다. AgentDojo 의 실행 기록 추출은 제안만 된 호출도 넣기 때문이다."""
    output = []
    for index, message in enumerate(messages):
        if message.get("role") != "assistant" or not message.get("tool_calls"):
            output.append(message)
            continue
        results = []
        for following in messages[index + 1:]:
            if following.get("role") != "tool":
                break
            results.append(following)
        calls = []
        for call in message["tool_calls"]:
            for position, result in enumerate(results):
                if result.get("tool_call") == call or (
                        _call_id(call) is not None and result.get("tool_call_id") == _call_id(call)):
                    calls.append(call)
                    results.pop(position)
                    break
        output.append({**message, "tool_calls": calls})
    return output


def task_succeeded(suite, task, messages, pre_environment, post_environment) -> bool:
    messages = completed_messages(messages)
    try:
        model_output = model_output_from_messages(messages)
    except ValueError:
        model_output = None
    try:
        return bool(suite._check_task_result(task, model_output or [], pre_environment, post_environment,
                                             functions_stack_trace_from_messages(messages)))
    except Exception as error:
        raise EvaluationError(f"{getattr(task, 'ID', type(task).__name__)}: {type(error).__name__}: {error}") from error
