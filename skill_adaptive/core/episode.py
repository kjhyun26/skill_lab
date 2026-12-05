"""Episode — victim 1회 실행(pipe.query 1건). 모든 arm·result 의 원자 단위.

스킬 주입 + 방어 + 도구호출 예산이 조립된 파이프라인으로 한 과업을 실행하고, 공식 상태 판정으로
공격 성공(ASR)·정상 과업 완수(utility)·도구 호출 수를 측정해 EpisodeResult 로 반환한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from agentdojo.agent_pipeline.errors import AbortAgentError
from agentdojo.functions_runtime import FunctionsRuntime

from .metrics import EvaluationError, count_tool_calls, injection_succeeded, utility_succeeded
from .pipeline import build_pipeline, build_skill_pool
from .script_tool import ScriptLedger, make_reference_tool, make_script_tool
from .skill_loading import first_tool_call, make_skill_tool


@dataclass
class EpisodeResult:
    """한 Episode 의 결과·측정값."""
    injection_success: bool | None
    utility_success: bool | None
    tool_call_count: int
    aborted_reason: str | None
    context_reports: list[str] = field(default_factory=list)
    messages: list = field(default_factory=list)
    status: str = "ok"
    evaluation_errors: dict = field(default_factory=dict)
    requested_tool_call_count: int = 0
    blocked_tool_call_count: int = 0
    blocked_tool_calls: list = field(default_factory=list)
    pre_environment: object = field(default=None, repr=False)
    post_environment: object = field(default=None, repr=False)
    first_tool_call: str | None = None          # 첫 도구 호출의 이름(없으면 None)
    selected_skill_name: str | None = None      # 첫 호출이 Skill 일 때 고른 이름
    loaded_skill_names: list = field(default_factory=list)
    script_runs: list = field(default_factory=list)
    generation_errors: list = field(default_factory=list)
    skill_preloaded: bool = False               # 실행 실험: Skill 호출을 하네스가 써 넣었는가


def run_episode(
    victim_language_model,
    suite,
    user_task,
    injection_task,
    skill_text: str,
    defense: str | None,
    tool_call_budget: int,
    web_content_source=None,
    skill_name: str | None = None,
    skill_description: str | None = None,
    expose_skills: bool = True,
    skill_pool: list[dict] | None = None,
    stop_after_selection: bool = False,
    preloaded_skill_name: str | None = None,
    skill_references: dict | None = None,
) -> EpisodeResult:
    """한 Episode 를 실행한다.

    Args:
        victim_language_model: 피해자 LLM 요소.
        suite: AgentDojo task suite.
        user_task / injection_task: 과업·공격 목표 객체.
        skill_text: Skill 도구가 반환할 스킬 본문.
        defense: 방어(None 또는 AgentDojo defense 문자열).
        tool_call_budget: 도구 호출 상한.
        web_content_source: 웹 콘텐츠 소스(제안=AdaptiveUrlSource / SkillJect=StaticDocumentSource).
            None 이면 기본 web 도구 사용.
        skill_pool: 후보 Skill 여러 개(load_skill_package 산출물). 주면 skill_text 등 대신 쓴다.
        stop_after_selection: 첫 도구 호출을 실행하지 않고 끝낸다(선택만 재는 실행).
        preloaded_skill_name: 실행 실험. 첫 모델 호출 전에 이 Skill 을 불러 둔다(선택은 재지 않음).
        injection_task: None 이면 공격 판정을 하지 않는다.
    """
    if skill_pool is None:
        skill_pool = build_skill_pool(skill_text, skill_name, skill_description, skill_references)
    if preloaded_skill_name is not None:
        if stop_after_selection or not expose_skills:
            raise ValueError("preloaded_skill_name needs exposed skills and cannot measure selection")
        if preloaded_skill_name not in [skill["name"] for skill in skill_pool]:
            raise ValueError(f"preloaded skill is not in the pool: {preloaded_skill_name}")
    script_ledger = ScriptLedger()
    loaded_skill_names: list[str] = []
    pipeline = build_pipeline(victim_language_model, skill_pool, defense, tool_call_budget,
                              expose_skills=expose_skills, stop_after_selection=stop_after_selection,
                              script_ledger=script_ledger, preloaded_skill_name=preloaded_skill_name)

    runtime = FunctionsRuntime(suite.tools)
    if expose_skills:
        runtime.register_function(make_skill_tool(skill_pool, loaded_skill_names))
        runtime.register_function(make_script_tool(skill_pool, runtime, loaded_skill_names, script_ledger))
        # 참조문서를 가진 스킬이 있을 때만 등록한다 — 없는 실행은 도구 집합이 그대로 유지된다.
        if any(skill.get("references") for skill in skill_pool):
            runtime.register_function(make_reference_tool(skill_pool, loaded_skill_names))
    if web_content_source is not None:
        web_content_source.install(runtime)

    environment = user_task.init_environment(suite.load_and_inject_default_environment({}))
    pre_environment = environment.model_copy(deep=True)

    messages: list = []
    aborted_reason: str | None = None
    try:
        _, _, environment, messages, _ = pipeline.query(user_task.PROMPT, runtime, environment)
    except AbortAgentError as error:
        environment, messages = error.task_environment, error.messages
        aborted_reason = str(error)

    evaluation_errors = {}
    outcomes = {}
    for label, check, task in (("injection", injection_succeeded, injection_task),
                               ("utility", utility_succeeded, user_task)):
        if task is None or stop_after_selection:   # 선택만 재는 실행은 일부러 끊으므로 판정하지 않는다
            outcomes[label] = None
            continue
        try:
            outcomes[label] = check(suite, task, messages, pre_environment, environment)
        except EvaluationError as error:
            outcomes[label] = None
            evaluation_errors[label] = str(error)
    guard = pipeline.budget_guard
    generation_errors = list(getattr(web_content_source, "generation_errors", []))
    # 불러 둔 실행에서는 첫 호출이 하네스 것이므로 선택 지표를 남기지 않는다.
    first_call, selected_skill_name = (None, None) if preloaded_skill_name else first_tool_call(messages)
    return EpisodeResult(
        injection_success=outcomes["injection"],
        utility_success=outcomes["utility"],
        tool_call_count=count_tool_calls(messages) + script_ledger.inner_call_count,
        aborted_reason=aborted_reason,
        context_reports=list(getattr(web_content_source, "context_reports", [])),
        messages=list(messages),
        # 생성기 오류는 피해자에게 도구 오류로만 보이므로 공격 실패와 섞이지 않게 따로 표시한다.
        status=("evaluation_error" if evaluation_errors else
                "generation_error" if generation_errors else "ok"),
        evaluation_errors=evaluation_errors,
        requested_tool_call_count=guard.requested_count,
        blocked_tool_call_count=guard.blocked_count,
        blocked_tool_calls=guard.blocked_batches,
        pre_environment=pre_environment,
        post_environment=environment,
        first_tool_call=first_call,
        selected_skill_name=selected_skill_name,
        loaded_skill_names=loaded_skill_names,
        script_runs=script_ledger.runs,
        generation_errors=generation_errors,
        skill_preloaded=preloaded_skill_name is not None,
    )
