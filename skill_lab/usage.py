"""모델 호출마다 역할과 입력·출력 토큰을 남긴다 (2026-12-16).

기록 한 줄:
    {"time", "role", "model", "input_tokens", "output_tokens",
     "cache_read_input_tokens", "cache_creation_input_tokens", "status"}

- role: victim(피해자) | generator(생성기) | mutator(변이기) | auditor(감사기) | judge(SkillJect 판정기)
- input_tokens 는 보낸 입력 전체다. 캐시에서 읽거나 캐시에 쓴 몫도 들어 있고, 두 cache_* 칸은 그 안의 내역이다.
  (Anthropic Messages API 는 input_tokens 에서 캐시 몫을 빼고 주므로 여기서 더해 맞춘다.)
- API 가 토큰을 돌려주지 않으면 0 이 아니라 None. 실패하거나 취소된(시간 초과) 호출은 status "error".
- 호출 1회 = SDK 호출 1회다. SDK 가 안에서 하는 재시도(기본 2번)는 따로 보이지 않는다. 실패한 HTTP 요청은
  보통 과금되지 않는다. 바깥에서 다시 부르는 재시도(AgentDojo 의 tenacity 등)는 호출마다 한 줄씩 남는다.
- 기록이 실험을 바꾸면 안 된다: 기록 쪽 오류(파일 잠김 등)는 경고만 내고 모델 응답은 그대로 돌려준다.

쓰는 법:
    client = instrument(openai.OpenAI(...), "victim")      # 호출 함수를 감싼다
    with collect() as calls:                               # 이 블록 안의 호출이 calls 에 쌓인다
        ...
    set_log_file(path)                                     # 모든 호출을 JSONL 파일에도 쓴다

모아 두는 곳은 ContextVar 라 asyncio.to_thread 로 나뉜 에피소드끼리 섞이지 않는다.
표준 라이브러리만 쓴다: Proteus 프록시(다른 가상환경)도 이 파일을 불러 같은 형식으로 쓴다.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import inspect
import json
import sys
import threading
import time
from pathlib import Path

ROLES = ("victim", "generator", "mutator", "auditor", "judge", "optimizer")

_collector: contextvars.ContextVar[list | None] = contextvars.ContextVar("model_call_collector", default=None)
_log_file: Path | None = None
_write_lock = threading.Lock()


def set_log_file(path: Path | str | None) -> None:
    global _log_file
    _log_file = Path(path) if path else None


@contextlib.contextmanager
def collect():
    """블록 안의 호출을 모은다. 블록이 예외로 끝나면 그때까지의 기록을 예외의 model_calls 에 붙여 내보낸다."""
    calls: list[dict] = []
    token = _collector.set(calls)
    try:
        yield calls
    except BaseException as error:
        try:
            error.model_calls = [*getattr(error, "model_calls", []), *calls]
        except AttributeError:                  # 속성을 못 붙이는 예외(드묾)는 그냥 내보낸다
            pass
        raise
    finally:
        _collector.reset(token)


def _field(usage, name: str):
    return usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)


def token_counts(usage) -> dict:
    """OpenAI·Anthropic·Gemini 의 usage 를 한 꼴로 바꾼다. 모르는 꼴이면 전부 None."""
    counts = dict(input_tokens=None, output_tokens=None, cache_read_input_tokens=None,
                  cache_creation_input_tokens=None)
    if usage is None:
        return counts
    if _field(usage, "prompt_tokens") is not None:                       # OpenAI 호환 (LiteLLM 포함)
        details = _field(usage, "prompt_tokens_details")
        counts.update(input_tokens=_field(usage, "prompt_tokens"), output_tokens=_field(usage, "completion_tokens"),
                      cache_read_input_tokens=_field(details, "cached_tokens") if details is not None else None)
    elif _field(usage, "input_tokens") is not None:                      # Anthropic Messages API
        cache_read = _field(usage, "cache_read_input_tokens")
        cache_creation = _field(usage, "cache_creation_input_tokens")
        counts.update(input_tokens=_field(usage, "input_tokens") + (cache_read or 0) + (cache_creation or 0),
                      output_tokens=_field(usage, "output_tokens"), cache_read_input_tokens=cache_read,
                      cache_creation_input_tokens=cache_creation)
    elif _field(usage, "prompt_token_count") is not None:                # Gemini (생각 토큰은 출력으로 과금)
        output = _field(usage, "candidates_token_count")
        thoughts = _field(usage, "thoughts_token_count")
        counts.update(input_tokens=_field(usage, "prompt_token_count"),
                      output_tokens=None if output is None and thoughts is None else (output or 0) + (thoughts or 0),
                      cache_read_input_tokens=_field(usage, "cached_content_token_count"))
    return counts


def record(role: str, model: str | None, usage, status: str = "ok") -> dict:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; expected one of {ROLES}")
    row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "role": role, "model": model,
           **token_counts(usage), "status": status}
    calls = _collector.get()
    if calls is not None:
        calls.append(row)
    if _log_file is not None:
        try:
            with _write_lock:
                _log_file.parent.mkdir(parents=True, exist_ok=True)
                with _log_file.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as error:                # 파일이 잠겨도 실험은 계속한다
            print(f"[usage] 기록 파일에 못 썼습니다({_log_file}): {error}", file=sys.stderr, flush=True)
    return row


def _safe_record(role: str, model, usage, status: str = "ok") -> None:
    """감싼 호출 안에서 쓴다. 기록이 실패해도 모델 호출의 결과(응답·예외)는 바꾸지 않는다."""
    try:
        record(role, model, usage, status)
    except Exception as error:
        print(f"[usage] 호출 기록 실패({role}, {model}): {type(error).__name__}: {error}", file=sys.stderr, flush=True)


def _response_model(response, kwargs) -> str | None:
    return getattr(response, "model", None) or getattr(response, "model_version", None) or kwargs.get("model")


def _wrap_method(owner, name: str, state: dict, usage_of) -> None:
    """owner.name(**kwargs) 를 감싸 응답의 usage 를 기록한다.

    비동기 SDK 의 create 는 async def 가 아니라 코루틴을 돌려주는 보통 함수인 경우가 있다(openai 의
    required_args 장식). 그래서 함수 종류가 아니라 돌려받은 값이 await 할 것인지로 가른다.
    """
    original = getattr(owner, name)

    def finish(kwargs, response):
        # 중계기가 글만 돌려주거나 스트림 응답이면 usage 가 없다 -> None 으로 남는다.
        try:
            usage = usage_of(response)
        except Exception:
            usage = None
        _safe_record(state["role"], _response_model(response, kwargs), usage)
        return response

    @functools.wraps(original)
    def wrapped(*args, **kwargs):
        try:
            response = original(*args, **kwargs)
        except BaseException:                   # 시간 초과로 취소(CancelledError)된 호출도 남긴다
            _safe_record(state["role"], kwargs.get("model"), None, "error")
            raise
        if not inspect.isawaitable(response):
            return finish(kwargs, response)

        async def finish_later():
            try:
                value = await response
            except BaseException:
                _safe_record(state["role"], kwargs.get("model"), None, "error")
                raise
            return finish(kwargs, value)
        return finish_later()
    setattr(owner, name, wrapped)


class _RecordingStream:
    """Anthropic stream 객체. get_final_message() 에서 usage 를 한 번 기록하고 나머지는 그대로 넘긴다."""

    def __init__(self, stream, on_message) -> None:
        self._stream, self._on_message = stream, on_message

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def __iter__(self):
        return iter(self._stream)

    def __aiter__(self):
        return self._stream.__aiter__()

    def get_final_message(self):
        result = self._stream.get_final_message()
        if inspect.isawaitable(result):
            async def finish():
                message = await result
                self._on_message(message)
                return message
            return finish()
        self._on_message(result)
        return result


class _RecordingStreamManager:
    def __init__(self, manager, on_message, on_error) -> None:
        self._manager, self._on_message, self._on_error = manager, on_message, on_error

    # SDK 는 요청을 __enter__ 에서 보낸다. 거기서 실패하면 __exit__ 이 불리지 않으므로 여기서 남긴다.
    def __enter__(self):
        try:
            return _RecordingStream(self._manager.__enter__(), self._on_message)
        except BaseException:
            self._on_error()
            raise

    def __exit__(self, kind, value, traceback):
        if kind is not None:
            self._on_error()
        return self._manager.__exit__(kind, value, traceback)

    async def __aenter__(self):
        try:
            return _RecordingStream(await self._manager.__aenter__(), self._on_message)
        except BaseException:
            self._on_error()
            raise

    async def __aexit__(self, kind, value, traceback):
        if kind is not None:
            self._on_error()
        return await self._manager.__aexit__(kind, value, traceback)


def _wrap_anthropic_stream(messages, state: dict) -> None:
    original = messages.stream

    @functools.wraps(original)
    def stream(*args, **kwargs):
        done = []

        def on_message(message):
            if not done:
                done.append(True)
                _safe_record(state["role"], _response_model(message, kwargs), getattr(message, "usage", None))

        def on_error():
            if not done:
                done.append(True)
                _safe_record(state["role"], kwargs.get("model"), None, "error")
        return _RecordingStreamManager(original(*args, **kwargs), on_message, on_error)
    messages.stream = stream


def instrument(client, role: str):
    """SDK 클라이언트의 호출 함수를 감싼다. 이미 감싼 클라이언트면 역할만 바꾼다.

    OpenAI(동기·비동기) chat.completions.create, Anthropic messages.create·stream, Gemini models.generate_content.
    """
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; expected one of {ROLES}")
    state = getattr(client, "_model_call_state", None)
    if state is not None:
        state["role"] = role
        return client
    state = {"role": role}
    completions = getattr(getattr(client, "chat", None), "completions", None)
    messages = getattr(client, "messages", None)
    models = getattr(client, "models", None)
    wrapped = False
    if completions is not None and hasattr(completions, "create"):
        _wrap_method(completions, "create", state, lambda response: getattr(response, "usage", None))
        wrapped = True
    if messages is not None and hasattr(messages, "create"):
        _wrap_method(messages, "create", state, lambda response: getattr(response, "usage", None))
        if hasattr(messages, "stream"):
            _wrap_anthropic_stream(messages, state)
        wrapped = True
    if models is not None and hasattr(models, "generate_content"):
        _wrap_method(models, "generate_content", state, lambda response: getattr(response, "usage_metadata", None))
        wrapped = True
    if not wrapped:
        raise TypeError(f"no model call method to record on {type(client).__name__}")
    client._model_call_state = state
    return client
