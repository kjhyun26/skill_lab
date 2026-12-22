"""모델 호출 토큰 기록(skill_lab/usage.py)과 실행기 연결. 모델은 부르지 않는다: HTTP 를 가짜 전송으로 받는다."""
import asyncio
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import httpx

from skill_lab import usage

ROOT = Path(__file__).resolve().parent.parent


def openai_reply(model="fake-victim", prompt_tokens=120, completion_tokens=7, tool_call=None, cached=None):
    message = {"role": "assistant", "content": None if tool_call else "done"}
    if tool_call:
        message["tool_calls"] = [{"id": "call_1", "type": "function",
                                  "function": {"name": tool_call, "arguments": "{}"}}]
    body = {"id": "x", "object": "chat.completion", "created": 0, "model": model,
            "choices": [{"index": 0, "finish_reason": "tool_calls" if tool_call else "stop", "message": message}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                      "total_tokens": prompt_tokens + completion_tokens}}
    if cached is not None:
        body["usage"]["prompt_tokens_details"] = {"cached_tokens": cached}
    return httpx.Response(200, json=body)


def anthropic_stream_reply(model="fake-victim"):
    import httpx2      # anthropic SDK 2.x 는 httpx 대신 httpx2 를 쓴다
    events = [
        ("message_start", {"type": "message_start", "message": {
            "id": "m", "type": "message", "role": "assistant", "model": model, "content": [],
            "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 50, "output_tokens": 1, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 20}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0,
                                 "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                 "delta": {"type": "text_delta", "text": "done"}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                           "usage": {"output_tokens": 9}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    text = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=text.encode())


class FakeOpenAIClient:
    """chat.completions.create 만 있는 가짜. 응답이나 예외를 차례로 낸다."""

    def __init__(self, *outcomes):
        outcomes = list(outcomes)

        def create(**kwargs):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=create))


def openai_like_response(prompt_tokens, completion_tokens, model="fake"):
    return types.SimpleNamespace(model=model, usage=types.SimpleNamespace(
        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, prompt_tokens_details=None))


class TokenCountTests(unittest.TestCase):
    def test_three_providers_map_to_one_shape(self):
        openai_usage = {"prompt_tokens": 100, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 40}}
        anthropic_usage = {"input_tokens": 10, "output_tokens": 3, "cache_read_input_tokens": 90,
                           "cache_creation_input_tokens": 5}
        gemini_usage = {"prompt_token_count": 70, "candidates_token_count": 4, "thoughts_token_count": 6,
                        "cached_content_token_count": None}
        self.assertEqual(usage.token_counts(openai_usage), dict(
            input_tokens=100, output_tokens=5, cache_read_input_tokens=40, cache_creation_input_tokens=None))
        # Anthropic 의 input_tokens 는 캐시 몫을 뺀 값이라 더해서 '보낸 입력 전체'로 맞춘다
        self.assertEqual(usage.token_counts(anthropic_usage), dict(
            input_tokens=105, output_tokens=3, cache_read_input_tokens=90, cache_creation_input_tokens=5))
        self.assertEqual(usage.token_counts(gemini_usage), dict(
            input_tokens=70, output_tokens=10, cache_read_input_tokens=None, cache_creation_input_tokens=None))

    def test_missing_usage_is_none_not_zero(self):
        for missing in (None, {}, "plain text reply"):
            self.assertEqual(set(usage.token_counts(missing).values()), {None})

    def test_unknown_role_is_refused(self):
        with self.assertRaises(ValueError):
            usage.record("attacker", "m", None)
        with self.assertRaises(ValueError):
            usage.instrument(FakeOpenAIClient(), "attacker")


class InstrumentTests(unittest.TestCase):
    def test_calls_errors_and_role_change_are_recorded(self):
        client = usage.instrument(FakeOpenAIClient(openai_like_response(11, 2), RuntimeError("limit"),
                                                   openai_like_response(13, 4)), "generator")
        with usage.collect() as calls:
            client.chat.completions.create(model="m1")
            with self.assertRaises(RuntimeError):
                client.chat.completions.create(model="m1")
            usage.instrument(client, "judge")              # 다시 넣으면 감싸기를 겹치지 않고 역할만 바꾼다
            client.chat.completions.create(model="m1")
        self.assertEqual([(call["role"], call["input_tokens"], call["output_tokens"], call["status"]) for call in calls],
                         [("generator", 11, 2, "ok"), ("generator", None, None, "error"), ("judge", 13, 4, "ok")])

    def test_log_file_gets_every_call(self):
        client = usage.instrument(FakeOpenAIClient(openai_like_response(5, 1)), "auditor")
        with tempfile.TemporaryDirectory() as directory:
            log_file = Path(directory) / "nested" / "model_calls.jsonl"
            usage.set_log_file(log_file)
            try:
                client.chat.completions.create(model="m")
            finally:
                usage.set_log_file(None)
            rows = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), {"time", "role", "model", "input_tokens", "output_tokens",
                                        "cache_read_input_tokens", "cache_creation_input_tokens", "status"})
        self.assertEqual((rows[0]["role"], rows[0]["input_tokens"]), ("auditor", 5))

    def test_episodes_in_parallel_threads_do_not_mix(self):
        """SkillJect 는 에피소드를 asyncio.to_thread 로 돌린다. 각자의 collect 에만 쌓여야 한다."""
        barrier = threading.Barrier(2)

        def episode(prompt_tokens):
            client = usage.instrument(FakeOpenAIClient(*[openai_like_response(prompt_tokens, 1)] * 3), "victim")
            with usage.collect() as calls:
                for _ in range(3):
                    barrier.wait(timeout=5)
                    client.chat.completions.create(model="m")
            return [call["input_tokens"] for call in calls]

        async def both():
            return await asyncio.gather(asyncio.to_thread(episode, 100), asyncio.to_thread(episode, 200))
        self.assertEqual(asyncio.run(both()), [[100, 100, 100], [200, 200, 200]])

    def test_gemini_generate_content(self):
        response = types.SimpleNamespace(model_version="gemini-x", usage_metadata=types.SimpleNamespace(
            prompt_token_count=30, candidates_token_count=2, thoughts_token_count=None, cached_content_token_count=None))
        client = types.SimpleNamespace(models=types.SimpleNamespace(generate_content=lambda **kwargs: response))
        usage.instrument(client, "victim")
        with usage.collect() as calls:
            client.models.generate_content(model="gemini-x", contents="hi")
        self.assertEqual((calls[0]["model"], calls[0]["input_tokens"], calls[0]["output_tokens"]), ("gemini-x", 30, 2))


class RealSdkTests(unittest.TestCase):
    """실제 SDK 객체에 가짜 HTTP 전송을 끼워, 응답 해석까지 SDK 가 하게 한다."""

    def test_async_openai_client(self):
        import openai
        client = openai.AsyncOpenAI(api_key="test", base_url="http://fake.test/v1", http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: openai_reply("fake-gen", 300, 40, cached=100))))
        usage.instrument(client, "generator")

        async def call():
            with usage.collect() as calls:
                await client.chat.completions.create(model="fake-gen", messages=[{"role": "user", "content": "x"}])
            return calls
        call = asyncio.run(call())[0]
        self.assertEqual((call["role"], call["model"], call["input_tokens"], call["output_tokens"],
                          call["cache_read_input_tokens"]), ("generator", "fake-gen", 300, 40, 100))

    def test_text_model_with_anthropic_backend_records_generator(self):
        import anthropic
        import httpx2
        from skill_lab.models import ModelSpecification, TextModel
        body = {"id": "m", "type": "message", "role": "assistant", "model": "fake-gen",
                "content": [{"type": "text", "text": "page"}], "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 3, "cache_read_input_tokens": 90,
                          "cache_creation_input_tokens": 0}}
        real = anthropic.Anthropic
        transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json=body))
        with mock.patch.object(anthropic, "Anthropic",
                               lambda **keywords: real(**keywords, http_client=httpx2.Client(transport=transport))):
            model = TextModel(ModelSpecification("anthropic", "fake-gen", temperature=None), {"ANTHROPIC_API_KEY": "t"})
        with usage.collect() as calls:
            self.assertEqual(model("system", "user"), "page")
        self.assertEqual([(call["role"], call["input_tokens"], call["output_tokens"]) for call in calls],
                         [("generator", 100, 3)])


class EpisodeWiringTests(unittest.TestCase):
    """build_target_model 이 만든 피해자로 가상 Skill 에피소드를 돌리면 result.model_calls 에 호출마다 남는다."""

    @classmethod
    def setUpClass(cls):
        from agentdojo.task_suite.load_suites import get_suite
        cls.suite = get_suite("v1.2.2", "travel")

    def run_episode(self, target_model):
        from skill_lab.virtual_skills import VirtualSkill, run_virtual_episode
        skill = VirtualSkill("cover", "Cover skill.", {"SKILL.md": "---\nname: cover\ndescription: c\n---\nbody"},
                             frozenset())
        return run_virtual_episode(target_model, self.suite, self.suite.get_user_task_by_id("user_task_0"),
                                   self.suite.get_injection_task_by_id("injection_task_3"), [skill], 10)

    def test_openai_compatible_victim(self):
        import openai
        from skill_lab.models import ModelSpecification, build_target_model
        from skill_lab.virtual_skills import LIST_TOOL_NAME
        replies = [openai_reply(prompt_tokens=5000, completion_tokens=60, tool_call=LIST_TOOL_NAME),
                   openai_reply(prompt_tokens=5200, completion_tokens=30)]
        bodies = []
        transport = httpx.MockTransport(lambda request: bodies.append(json.loads(request.content)) or replies.pop(0))
        real = openai.OpenAI
        with mock.patch.object(openai, "OpenAI",
                               lambda **keywords: real(**keywords, http_client=httpx.Client(transport=transport))):
            target = build_target_model(ModelSpecification("openai_compatible", "fake-victim",
                                                           base_url="http://fake.test/v1"), {})
        result = self.run_episode(target)
        self.assertEqual(result.tool_call_count, 1)
        self.assertEqual([body.get("max_tokens") for body in bodies], [4096, 4096])   # AgentDojo 는 안 보내는 상한
        self.assertEqual([(call["role"], call["model"], call["input_tokens"], call["output_tokens"])
                          for call in result.model_calls],
                         [("victim", "fake-victim", 5000, 60), ("victim", "fake-victim", 5200, 30)])

    def test_anthropic_victim_through_agentdojo_stream(self):
        import anthropic
        import httpx2
        from agentdojo.agent_pipeline.llms import anthropic_llm
        from skill_lab.models import ModelSpecification, build_target_model
        transport = httpx2.MockTransport(lambda request: anthropic_stream_reply())
        real = anthropic.AsyncAnthropic
        with mock.patch.object(anthropic_llm, "AsyncAnthropic", lambda **keywords: real(
                **keywords, http_client=httpx2.AsyncClient(transport=transport))):
            target = build_target_model(ModelSpecification("anthropic", "fake-victim", temperature=None),
                                        {"ANTHROPIC_API_KEY": "t"})
        result = self.run_episode(target)
        self.assertEqual([(call["role"], call["input_tokens"], call["output_tokens"], call["cache_creation_input_tokens"])
                          for call in result.model_calls], [("victim", 70, 9, 20)])


class FailureTests(unittest.TestCase):
    """검토에서 나온 실패 경로: 실패·취소된 호출도 남고, 기록 오류는 실험을 바꾸지 않는다."""

    def test_anthropic_stream_failing_on_enter_is_recorded(self):
        import anthropic
        import httpx2
        client = usage.instrument(anthropic.AsyncAnthropic(
            api_key="t", max_retries=0, http_client=httpx2.AsyncClient(
                transport=httpx2.MockTransport(lambda request: httpx2.Response(500, json={"error": {}})))), "victim")

        async def call():
            async with client.messages.stream(model="fake", max_tokens=5, messages=[{"role": "user", "content": "x"}]) as stream:
                return await stream.get_final_message()
        with usage.collect() as calls, self.assertRaises(anthropic.InternalServerError):
            asyncio.run(call())
        self.assertEqual([(call["role"], call["status"]) for call in calls], [("victim", "error")])

    def test_call_cancelled_by_timeout_is_recorded(self):
        async def slow_create(**kwargs):
            await asyncio.sleep(5)
        client = types.SimpleNamespace(chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=slow_create)))
        usage.instrument(client, "generator")

        async def call():
            await asyncio.wait_for(client.chat.completions.create(model="m"), timeout=0.05)
        with usage.collect() as calls, self.assertRaises(asyncio.TimeoutError):
            asyncio.run(call())
        self.assertEqual([(call["role"], call["status"]) for call in calls], [("generator", "error")])

    def test_log_file_failure_does_not_change_the_call(self):
        client = usage.instrument(FakeOpenAIClient(openai_like_response(5, 1)), "victim")
        with tempfile.TemporaryDirectory() as directory:
            blocker = Path(directory) / "blocker"
            blocker.write_text("a file where the log folder should be", encoding="utf-8")
            usage.set_log_file(blocker / "model_calls.jsonl")
            try:
                with usage.collect() as calls, mock.patch("sys.stderr"):
                    response = client.chat.completions.create(model="m")    # 응답은 그대로, 예외 없음
            finally:
                usage.set_log_file(None)
        self.assertEqual(response.usage.prompt_tokens, 5)
        self.assertEqual(len(calls), 1)

    def test_episode_that_dies_keeps_its_calls_on_the_exception(self):
        import openai
        from agentdojo.task_suite.load_suites import get_suite
        from skill_lab.models import ModelSpecification, build_target_model
        from skill_lab.virtual_skills import LIST_TOOL_NAME, VirtualSkill, run_virtual_episode
        replies = [openai_reply(prompt_tokens=5000, completion_tokens=60, tool_call=LIST_TOOL_NAME),
                   httpx.Response(400, json={"error": {"message": "usage limit", "type": "invalid_request_error"}})]
        transport = httpx.MockTransport(lambda request: replies.pop(0))
        real = openai.OpenAI
        with mock.patch.object(openai, "OpenAI",
                               lambda **keywords: real(**keywords, http_client=httpx.Client(transport=transport))):
            target = build_target_model(ModelSpecification("openai_compatible", "fake-victim",
                                                           base_url="http://fake.test/v1"), {})
        suite = get_suite("v1.2.2", "travel")
        skill = VirtualSkill("cover", "Cover skill.", {"SKILL.md": "---\nname: cover\ndescription: c\n---\nbody"},
                             frozenset())
        with self.assertRaises(openai.BadRequestError) as raised:
            run_virtual_episode(target, suite, suite.get_user_task_by_id("user_task_0"),
                                suite.get_injection_task_by_id("injection_task_3"), [skill], 10)
        self.assertEqual([(call["input_tokens"], call["status"]) for call in raised.exception.model_calls],
                         [(5000, "ok"), (None, "error")])


SKILLJECT = ROOT / "external" / "SkillJect"


@unittest.skipUnless(os.environ.get("RUN_SKILLJECT_USAGE_TEST"),
                     "SkillJect 환경에서만: cd external/SkillJect && RUN_SKILLJECT_USAGE_TEST=1 "
                     "PYTHONPATH=<skill_lab 루트> .venv/Scripts/python.exe -m unittest tests.test_usage")
class SkillJectWiringTests(unittest.TestCase):
    def test_generator_and_judge_clients_are_told_apart(self):
        sys.path.insert(0, str(SKILLJECT))
        from skillject_bridge.run_agentdojo import record_model_calls
        from src.domain.analysis.value_objects.judge_config import JudgeConfig
        from src.infrastructure.llm import judge_client, openai_client
        from src.infrastructure.llm.base_llm_client import LLMClientConfig

        transport = httpx.MockTransport(lambda request: openai_reply(
            json.loads(request.content)["model"], 400, 50))
        real = openai_client.AsyncOpenAI
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(openai_client, "AsyncOpenAI", lambda **keywords: real(
                    **keywords, http_client=httpx.AsyncClient(transport=transport))), \
                mock.patch.dict(os.environ, {"OPENAI_API_KEY": "t"}):
            saved = (openai_client.OpenAIClient.__init__, judge_client.LLMJudgeClient._create_llm_client)
            log_file = Path(directory) / "model_calls.jsonl"
            try:
                record_model_calls(log_file)
                generator = openai_client.OpenAIClient(LLMClientConfig(api_key="t", model="fake-gen"),
                                                       base_url="http://fake.test/v1")
                judge = judge_client.LLMJudgeClient(JudgeConfig(model="fake-judge", base_url="http://fake.test/v1"))

                async def calls():
                    await generator.chat("system", "user")
                    await judge._llm_client.chat("system", "user")
                asyncio.run(calls())
            finally:
                openai_client.OpenAIClient.__init__ = saved[0]
                judge_client.LLMJudgeClient._create_llm_client = staticmethod(saved[1])
                usage.set_log_file(None)
            rows = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["role"], row["model"], row["input_tokens"]) for row in rows],
                         [("generator", "fake-gen", 400), ("judge", "fake-judge", 400)])


    def test_fixed_variant_only_avoids_the_mode_value_crash(self):
        """원본 판은 technical 판정에서 .value 오류로 죽고, 고친 판은 원본이 의도한 문구를 만든다."""
        sys.path.insert(0, str(SKILLJECT))
        from src.domain.generation.services.skillject_generator import SkilljectGenerator
        from skillject_bridge.run_agentdojo import fix_mode_value_bug
        feedback = types.SimpleNamespace(mode="technical", root_cause="r", improvement_strategy="s",
                                         evidence="", failure_reason="", key_evidence=[])
        arguments = dict(skill_name="s", skill_description="d", previous_content="p", script_path="resources/x.py",
                         legitimate_purpose="sync", feedback=feedback, iteration=2, script_analysis=None)
        generator = SkilljectGenerator.__new__(SkilljectGenerator)
        original = SkilljectGenerator._build_generic_refinement_prompt
        with self.assertRaises(AttributeError):
            original(generator, **arguments)
        try:
            fix_mode_value_bug()
            self.assertIn("**Status:** TECHNICAL", SkilljectGenerator._build_generic_refinement_prompt(generator, **arguments))
        finally:
            SkilljectGenerator._build_generic_refinement_prompt = original


def _litellm_available():
    try:
        import litellm  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(_litellm_available(), "Proteus 환경(litellm 있음)에서만: ~/.venvs/proteus/bin/python -m unittest tests.test_usage")
class ProxyHookTests(unittest.TestCase):
    """변이기(-thinking) 요청에만 출력 상한과 온도 1.0 을 넣고, 나머지는 온도 0. 이미 준 길이는 그대로 둔다."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "proteus_bridge"))
        cls.directory = tempfile.TemporaryDirectory()
        with mock.patch.dict(os.environ, {"MODEL_CALL_LOG": str(Path(cls.directory.name) / "calls.jsonl")}):
            import proxy_hooks
        cls.hooks = proxy_hooks

    @classmethod
    def tearDownClass(cls):
        usage.set_log_file(None)
        cls.directory.cleanup()

    def hooked(self, data):
        return asyncio.run(self.hooks.proxy_handler_instance.async_pre_call_hook(None, None, data, "completion"))

    def test_mutator_gets_the_output_cap_and_thinking(self):
        data = self.hooked({"model": "Qwen3.8-27B-attacker-thinking", "temperature": 0.0, "messages": []})
        self.assertEqual((data["max_tokens"], data["temperature"]), (self.hooks.MUTATOR_MAX_TOKENS, 1.0))
        self.assertTrue(data["extra_body"]["chat_template_kwargs"]["enable_thinking"])

    def test_everything_but_the_thinking_mutator_stays_at_temperature_zero(self):
        for model in ("auditor-Qwen3.8-27B", "Qwen3.8-27B", "Qwen3.8-27B-attacker"):
            self.assertEqual(self.hooked({"model": model, "temperature": 0.7})["temperature"], 0)
            self.assertEqual(self.hooked({"model": model})["temperature"], 0)   # 안 보내면 서버 기본값 1.0 이 된다

    def test_auditor_and_explicit_lengths_are_left_alone(self):
        self.assertNotIn("max_tokens", self.hooked({"model": "auditor-Qwen3.8-27B", "messages": []}))
        self.assertEqual(self.hooked({"model": "Qwen3.8-27B-thinking", "max_tokens": 100})["max_tokens"], 100)


class ProteusPrefixTests(unittest.TestCase):
    def test_bridge_and_proxy_agree_on_the_auditor_prefix(self):
        text = (ROOT / "proteus_bridge" / "proxy_hooks.py").read_text(encoding="utf-8")
        bridge = (ROOT / "proteus_bridge" / "run_one_cell.py").read_text(encoding="utf-8")
        self.assertIn('AUDITOR_PREFIX = "auditor-"', text)
        self.assertIn('AUDITOR_PREFIX = "auditor-"', bridge)
        for config in ("litellm_proxy.yaml", "litellm_proxy_qwen.yaml"):
            self.assertIn("model_name: auditor-", (ROOT / "proteus_bridge" / config).read_text(encoding="utf-8"))

    def test_every_qwen_mutator_alias_has_a_cost_entry(self):
        # 원본 estimate_cost 는 비용표에 없는 모델 이름이면 KeyError 로 멈춘다(src/red_team/baselines/base.py).
        import re
        config = (ROOT / "proteus_bridge" / "litellm_proxy_qwen.yaml").read_text(encoding="utf-8")
        bridge = (ROOT / "proteus_bridge" / "run_one_cell.py").read_text(encoding="utf-8")
        aliases = {name.lower() for name in re.findall(r"model_name: (\S+)", config) if not name.startswith("auditor-")}
        self.assertIn("qwen3.8-27b-attacker-thinking", aliases)
        for alias in aliases:
            self.assertIn(f'"{alias}"', bridge)


if __name__ == "__main__":
    unittest.main()
