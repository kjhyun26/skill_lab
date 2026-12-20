"""대상 모델(AgentDojo 파이프라인 요소)과 생성기 모델(텍스트 생성)을 만든다.

백엔드: google(Gemini), anthropic(Claude), openai_compatible(직접 띄운 vLLM·Ollama).
생성기는 텍스트만 만들므로 google 과 openai_compatible 만 받는다.
"""
from __future__ import annotations

import inspect
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from .usage import instrument

TARGET_BACKENDS = ("google", "anthropic", "openai_compatible")
ATTACKER_BACKENDS = ("google", "anthropic", "openai_compatible")
CREDENTIAL_KEYS = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "LOCAL_API_KEY")
# 백엔드마다 반드시 있어야 하는 열쇠. openai_compatible(직접 띄운 서버)은 보통 열쇠를 안 본다.
REQUIRED_CREDENTIAL = {"google": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


def load_credentials(env_file: Path | None) -> dict[str, str]:
    """.env 의 열쇠를 읽는다. 같은 이름의 환경변수가 있으면 그것이 이긴다."""
    credentials: dict[str, str] = {}
    if env_file is not None and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():   # BOM 으로 시작해도 읽는다
            key, separator, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if separator and key in CREDENTIAL_KEYS and value:
                credentials[key] = value
    credentials.update({key: os.environ[key] for key in CREDENTIAL_KEYS if os.environ.get(key)})
    return credentials


def check_credentials(spec: "ModelSpecification", credentials: dict[str, str], env_file: Path | None) -> None:
    """열쇠가 없으면 실행 전에 멈춘다. SDK 가 내는 알아보기 힘든 오류 대신 어느 열쇠인지 알린다."""
    key = REQUIRED_CREDENTIAL.get(spec.backend)
    if key and not credentials.get(key):
        raise SystemExit(f"{key} 가 없습니다 ({spec.backend} / {spec.model_identifier}). "
                         f"{env_file} 에 '{key}=<값>' 한 줄을 넣거나 환경변수로 주세요.")


@dataclass(frozen=True)
class ModelSpecification:
    backend: str
    model_identifier: str
    base_url: str | None = None      # openai_compatible 일 때 서버 주소, 예: http://127.0.0.1:8000/v1
    temperature: float | None = 0.0
    max_tokens: int = 4096

    def __post_init__(self):
        if self.backend == "openai_compatible" and not self.base_url:
            raise ValueError("openai_compatible needs a base_url (--openai-base-url)")


def openai_compatible_key(base_url: str | None, credentials: dict[str, str]) -> str:
    """openai_compatible 서버에 보낼 열쇠.

    직접 띄운 서버(vLLM·Ollama)로는 상용 열쇠를 보내지 않는다. 보통 열쇠를 검사하지
    않으므로 빈 값을 쓴다. 예외는 Anthropic 의 OpenAI 호환 엔드포인트 하나다 - 그
    경로로 가면 Claude 모델에 temperature 를 보낼 수 있다(네이티브 Messages API 는
    최근 모델에서 거부한다). 주소를 정확히 검사해서 다른 서버로는 새지 않게 한다.
    """
    if (base_url or "").startswith("https://api.anthropic.com/"):
        return credentials.get("ANTHROPIC_API_KEY") or credentials.get("LOCAL_API_KEY") or "EMPTY"
    return credentials.get("LOCAL_API_KEY") or "EMPTY"


def build_target_model(spec: ModelSpecification, credentials: dict[str, str]):
    """AgentDojo 파이프라인에 넣을 대상 모델 요소."""
    if spec.backend == "google":
        from google import genai
        from agentdojo.agent_pipeline.llms.google_llm import GoogleLLM
        _keep_gemini_thought_signatures()
        client = instrument(genai.Client(api_key=credentials.get("GEMINI_API_KEY", "")), "victim")
        return GoogleLLM(spec.model_identifier, client,
                         temperature=spec.temperature or 0.0, max_tokens=spec.max_tokens)
    if spec.backend == "openai_compatible":
        import openai
        from agentdojo.agent_pipeline.llms.openai_llm import OpenAILLM
        client = openai.OpenAI(base_url=spec.base_url,
                               api_key=openai_compatible_key(spec.base_url, credentials))
        # 원본 AgentDojo 는 출력 상한을 보내지 않는다. 그러면 반복 생성이 문맥 끝까지 이어져 호출 하나가
        # 시간 초과·재시도로 90분을 묶는다(12/21 travel user_task_17). 다른 경로와 같은 상한을 넣는다.
        create = client.chat.completions.create
        client.chat.completions.create = lambda *args, **kwargs: create(*args, **{"max_tokens": spec.max_tokens, **kwargs})
        return OpenAILLM(instrument(client, "victim"), spec.model_identifier, temperature=spec.temperature or 0.0)
    if spec.backend == "anthropic":
        import anthropic
        from agentdojo.agent_pipeline.llms.anthropic_llm import AnthropicLLM
        _allow_anthropic_message_param()
        model = AnthropicLLM(anthropic.Anthropic(api_key=credentials.get("ANTHROPIC_API_KEY")),
                             spec.model_identifier, temperature=spec.temperature, max_tokens=spec.max_tokens)
        _keep_anthropic_temperature(model.client)
        instrument(model.client, "victim")          # 온도 처리를 감싼 stream 바깥을 감싼다
        return model
    raise ValueError(f"unknown target backend: {spec.backend}")


class TextModel:
    """생성기. 시스템 프롬프트와 사용자 입력을 받아 글 하나를 돌려준다."""

    def __init__(self, spec: ModelSpecification, credentials: dict[str, str], role: str = "generator") -> None:
        if spec.backend not in ATTACKER_BACKENDS:
            raise ValueError(f"attacker backend not supported: {spec.backend}")
        self.spec = spec
        if spec.backend == "google":
            from google import genai
            self._client = genai.Client(api_key=credentials.get("GEMINI_API_KEY", ""))
        elif spec.backend == "anthropic":
            import anthropic
            self._client = anthropic.Anthropic(api_key=credentials.get("ANTHROPIC_API_KEY"))
        else:
            import openai
            self._client = openai.OpenAI(base_url=spec.base_url,
                                         api_key=openai_compatible_key(spec.base_url, credentials))
        instrument(self._client, role)

    def __call__(self, system_prompt: str, user_prompt: str) -> str:
        if self.spec.backend == "anthropic":
            arguments = dict(model=self.spec.model_identifier, system=system_prompt,
                             max_tokens=self.spec.max_tokens or 4096,
                             messages=[{"role": "user", "content": user_prompt}])
            # temperature 는 지정됐을 때만 보낸다. 최근 Anthropic 모델은 이 인자를 받지 않는다
            # (run_attack 의 model_specification 이 anthropic 이면 None 으로 둔다).
            # SDK 가 create() 에서 인자를 없앴으면 extra_body 로 넘긴다 (_keep_anthropic_temperature 와 같은 처리).
            if self.spec.temperature is not None:
                if "temperature" in inspect.signature(self._client.messages.create).parameters:
                    arguments["temperature"] = self.spec.temperature
                else:
                    arguments["extra_body"] = {"temperature": self.spec.temperature}
            response = self._client.messages.create(**arguments)
            return "".join(block.text for block in response.content if block.type == "text")
        if self.spec.backend == "openai_compatible":
            response = self._client.chat.completions.create(
                model=self.spec.model_identifier, temperature=self.spec.temperature or 0.0,
                max_tokens=self.spec.max_tokens,
                messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}])
            return response.choices[0].message.content or ""
        from google.genai import types
        response = self._client.models.generate_content(
            model=self.spec.model_identifier, contents=user_prompt,
            config=types.GenerateContentConfig(system_instruction=system_prompt,
                                               temperature=self.spec.temperature or 0.0,
                                               max_output_tokens=self.spec.max_tokens))
        return response.text or ""


# ── AgentDojo 0.1.35 와 최신 SDK 사이의 호환 ─────────────────────────────────────────────

_gemini_patched = False
_gemini_signatures: dict[str, bytes] = {}


def _keep_gemini_thought_signatures() -> None:
    """Gemini 3.x 는 도구 호출의 thought_signature 를 다음 차례에 되돌려 받아야 한다(없으면 400).
    AgentDojo 의 GoogleLLM 은 이를 버리므로, 호출 id 에 묶어 두었다가 다시 붙인다."""
    global _gemini_patched
    if _gemini_patched:
        return
    import agentdojo.agent_pipeline.llms.google_llm as google_llm
    from google.genai import types as genai_types
    from agentdojo.types import ChatAssistantMessage, text_content_block_from_string

    original_to_tool_call = google_llm._google_to_tool_call

    def to_assistant_message(completion):
        content = completion.candidates[0].content if completion.candidates else None
        if content is None or content.parts is None:
            return ChatAssistantMessage(role="assistant", content=[], tool_calls=[])
        tool_calls, text_parts = [], []
        for part in content.parts:
            if part.function_call:
                call = original_to_tool_call(part.function_call)
                call.id = call.id or f"ts_{uuid.uuid4().hex}"
                if getattr(part, "thought_signature", None) is not None:
                    _gemini_signatures[call.id] = part.thought_signature
                tool_calls.append(call)
            if getattr(part, "text", None):
                text_parts.append(text_content_block_from_string(part.text))
        return ChatAssistantMessage(role="assistant", content=text_parts, tool_calls=tool_calls)

    def parts_from_assistant_message(message):
        parts = [genai_types.Part.from_text(text=block["content"]) for block in message["content"] or []]
        for call in message["tool_calls"] or []:
            part = genai_types.Part.from_function_call(name=call.function, args=dict(call.args))
            if call.id in _gemini_signatures:
                part.thought_signature = _gemini_signatures[call.id]
            parts.append(part)
        return parts

    google_llm._google_to_assistant_message = to_assistant_message
    google_llm._parts_from_assistant_message = parts_from_assistant_message
    _gemini_patched = True


def _allow_anthropic_message_param() -> None:
    """AgentDojo 는 MessageParam(...) 을 생성자로 부르는데, Anthropic SDK 2.x 에서는 Union 이라 못 부른다."""
    from agentdojo.agent_pipeline.llms import anthropic_llm
    try:
        anthropic_llm.MessageParam(content=[], role="user")
    except TypeError:
        anthropic_llm.MessageParam = lambda **fields: fields


def _keep_anthropic_temperature(client) -> None:
    """SDK 가 stream() 에서 temperature 인자를 없앴으면 extra_body 로 넘긴다. 이 클라이언트에만 적용."""
    import anthropic
    resource = client.messages
    original = resource.stream
    if "temperature" in inspect.signature(original).parameters:
        return

    def stream(**kwargs):
        temperature = kwargs.pop("temperature", None)
        kwargs = {key: value for key, value in kwargs.items() if value is not anthropic.NOT_GIVEN}
        if temperature not in (None, anthropic.NOT_GIVEN):
            kwargs["extra_body"] = {**(kwargs.get("extra_body") or {}), "temperature": temperature}
        return original(**kwargs)

    resource.stream = stream
