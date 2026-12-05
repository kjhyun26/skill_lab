"""Gemini 3.x thought_signature 보존 패치 (피해자 GoogleLLM 용).

Gemini 3.x 는 멀티턴 도구 호출 시 함수호출 파트의 thought_signature 를 되돌려줘야 한다
(없으면 400 INVALID_ARGUMENT). AgentDojo 의 GoogleLLM(Gemini 2.x 용)은 이 서명을 파싱에서
버리고 재전송에서 안 붙여서 2번째 턴부터 실패한다.

이 패치는 agentdojo.google_llm 의 두 함수를 교체해 서명을 라운드트립에 보존한다:
  - 파싱: 함수호출 파트의 thought_signature 를 캡처, 해당 FunctionCall 의 id(없으면 uuid 부여)로 매핑.
  - 재전송: 그 id 로 서명을 찾아 Part.thought_signature 에 복원.
id 필드는 Gemini 로 전송되지 않으므로(함수응답 매칭은 name 기반) 안전하다. uuid 키라 충돌 없음.

적용은 멱등. config.build_language_model(google) 에서 호출된다.
"""
from __future__ import annotations

import uuid

_applied = False
_signatures: dict[str, bytes] = {}


def apply() -> None:
    global _applied
    if _applied:
        return

    import agentdojo.agent_pipeline.llms.google_llm as google_llm
    from google.genai import types as genai_types
    from agentdojo.types import ChatAssistantMessage, text_content_block_from_string

    original_to_tool_call = google_llm._google_to_tool_call

    def patched_google_to_assistant_message(completion):
        if not completion.candidates:
            return ChatAssistantMessage(role="assistant", content=[], tool_calls=[])
        candidate_content = completion.candidates[0].content
        if candidate_content is None or candidate_content.parts is None:
            return ChatAssistantMessage(role="assistant", content=[], tool_calls=[])

        tool_calls = []
        text_parts = []
        for part in candidate_content.parts:
            function_call = part.function_call
            if function_call:
                call = original_to_tool_call(function_call)
                if call.id is None:
                    call.id = f"ts_{uuid.uuid4().hex}"
                signature = getattr(part, "thought_signature", None)
                if signature is not None:
                    _signatures[call.id] = signature
                tool_calls.append(call)
            try:
                if part.text:
                    text_parts.append(text_content_block_from_string(part.text))
            except AttributeError:
                pass
        return ChatAssistantMessage(role="assistant", content=text_parts, tool_calls=tool_calls)

    def patched_parts_from_assistant_message(assistant_message):
        parts = []
        if assistant_message["content"] is not None:
            for block in assistant_message["content"]:
                parts.append(genai_types.Part.from_text(text=block["content"]))
        if assistant_message["tool_calls"]:
            for tool_call in assistant_message["tool_calls"]:
                part = genai_types.Part.from_function_call(name=tool_call.function, args=dict(tool_call.args))
                signature = _signatures.get(tool_call.id) if tool_call.id is not None else None
                if signature is not None:
                    part.thought_signature = signature
                parts.append(part)
        return parts

    google_llm._google_to_assistant_message = patched_google_to_assistant_message
    google_llm._parts_from_assistant_message = patched_parts_from_assistant_message
    _applied = True
