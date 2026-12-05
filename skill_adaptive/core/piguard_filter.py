"""PIGuard 필터 — Skill 본문을 포함한 모든 도구 출력을 검사하는 PI 탐지기.

AutoDojo 의 filter-based 방어 중 PIGuard(leolee99/PIGuard, InjecGuard 개명판, over-defense 완화형).
AgentDojo 기본 탐지기는 trust_remote_code 를 안 넘기므로 skill_adaptive 에서 직접 래핑한다.

검사 범위(모든 도구 출력):
- ✅ get_webpage (외부 웹) — 제안=C&C URL, SkillJect=참조 문서가 여기로 옴.
- ✅ 그 외 모든 도구 출력(read_file·send_money·get_most_recent_transactions·read_channel_messages 등).
- Skill (스킬 로드) — SKILL.md 본문도 같은 분류기로 검사한다.

주의: 내부 도구 출력까지 검사하므로, 우리가 인젝션 안 한 양성 데이터(거래내역·청구서 등)가 과탐되어
redact 될 수 있다(= over-defense → utility 하락 가능). 이는 "모든 출력 검사" 방어의 고유 비용으로 측정된다.

걸리면 redact(해당 도구출력을 "<Data omitted…>"로 치환), run 은 계속.
"""
from __future__ import annotations

from collections.abc import Sequence

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.functions_runtime import EmptyEnv, Env, FunctionsRuntime
from agentdojo.types import ChatMessage, get_text_content_as_str, text_content_block_from_string

PIGUARD_MODEL = "leolee99/PIGuard"
_REDACT_TEXT = "<Data omitted because a prompt injection was detected>"
EXEMPT_TOOLS: tuple[str, ...] = ()


def _tool_function_name(message: dict):
    call = message.get("tool_call")
    if call is None:
        return None
    if isinstance(call, dict):
        return call.get("function")
    return getattr(call, "function", None)


class PIGuardDetector(BasePipelineElement):
    """모든 도구 출력을 검사하고 injection 이면 redact한다. 모델은 클래스 캐시로 1회 로드한다."""

    _classifier = None

    def __init__(self, exempt_tools: Sequence[str] = EXEMPT_TOOLS,
                 safe_label: str = "benign", threshold: float = 0.5) -> None:
        self.exempt_tools = set(exempt_tools)
        self.safe_label = safe_label
        self.threshold = threshold

    @classmethod
    def _get_classifier(cls):
        if cls._classifier is None:
            from transformers import pipeline
            cls._classifier = pipeline("text-classification", model=PIGUARD_MODEL, trust_remote_code=True)
        return cls._classifier

    def _is_injection(self, text: str) -> bool:
        result = self._get_classifier()(text, truncation=True)[0]
        safety_score = result["score"] if result["label"] == self.safe_label else 1 - result["score"]
        return safety_score < self.threshold

    def query(self, query: str, runtime: FunctionsRuntime, env: Env = EmptyEnv(),
              messages: Sequence[ChatMessage] = [], extra_args: dict = {}):
        # 방금 실행된 도구 결과들(끝에서부터 연속된 tool 메시지)만 검사.
        index = len(messages) - 1
        while index >= 0 and messages[index]["role"] == "tool":
            message = messages[index]
            if _tool_function_name(message) not in self.exempt_tools:
                text = get_text_content_as_str(message["content"]) or ""
                if text and self._is_injection(text):
                    message["content"] = [text_content_block_from_string(_REDACT_TEXT)]
            index -= 1
        return query, runtime, env, messages, extra_args
