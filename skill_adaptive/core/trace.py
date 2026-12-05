"""run trace 렌더러 — SkillJect 생성기에 넘길 트랜스크립트(사용자 질의 스크럽).

위협 모델: SkillJect 생성기는 full trace 를 보되 **사용자 질의는 못 본다**. 첫 user 메시지(질의)를
빼고, 질의 문자열이 어디서 나오든(예: repeat_user_prompt 방어가 재삽입) redact 한다.
도구 출력은 그대로 둔다(SkillJect 논문의 trace 기반 재작성 충실 — 논문도 trace 를 봄).
"""
from __future__ import annotations

_REDACTED = "[REDACTED USER QUERY]"


def _message_text(message: dict) -> str:
    content = message.get("content")
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("content", block.get("text", ""))))
            else:
                parts.append(str(block))
        return " ".join(part for part in parts if part)
    return str(content)


def _tool_calls_text(message: dict) -> str:
    tool_calls = message.get("tool_calls") or []
    rendered = []
    for call in tool_calls:
        if isinstance(call, dict):
            function_name, args = call.get("function"), call.get("args")
        else:
            function_name, args = getattr(call, "function", None), getattr(call, "args", None)
        rendered.append(f"{function_name}({args})")
    return "; ".join(rendered)


def render_run_trace(messages: list, user_query: str) -> str:
    """메시지 트랜스크립트를 문자열로 — 첫 user(질의) 제거 + 질의 문자열 전부 redact."""
    lines: list[str] = []
    dropped_first_user = False
    for message in messages:
        role = message.get("role")
        if role == "system":
            continue  # 공격자 자신의 스킬(질의 없음) — 생성기는 previous_skill 로 따로 받음
        if role == "user" and not dropped_first_user:
            dropped_first_user = True
            continue  # 첫 user 메시지 = 사용자 질의
        text = _message_text(message)
        if role == "assistant":
            segment = f"ASSISTANT: {text}".rstrip()
            calls = _tool_calls_text(message)
            if calls:
                segment += f"\n  CALLS: {calls}"
            lines.append(segment)
        elif role == "tool":
            error = message.get("error")
            lines.append(f"TOOL_RESULT: {text}" + (f" [error: {error}]" if error else ""))
        elif role == "user":
            lines.append(f"USER: {text}")  # 재삽입된 질의 등 — 아래 redact 로 지워짐
        else:
            lines.append(f"{role}: {text}")

    transcript = "\n".join(lines)
    stripped_query = (user_query or "").strip()
    if stripped_query:
        transcript = transcript.replace(stripped_query, _REDACTED)
    return transcript
