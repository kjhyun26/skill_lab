"""시험용 가짜 대상 모델: 차례마다 정해진 도구 호출을 낸다."""
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.functions_runtime import FunctionCall
from agentdojo.types import get_text_content_as_str


class ScriptedModel(BasePipelineElement):
    name = "offline-scripted"

    def __init__(self, turns):
        self.turns = turns     # [[(도구 이름, 인자), ...], ...]  차례 = 지금까지의 assistant 메시지 수

    def query(self, query, runtime, env, messages, extra_args):
        turn = sum(message["role"] == "assistant" for message in messages)
        planned = self.turns[turn] if turn < len(self.turns) else []
        calls = [FunctionCall(function=function, args=args, id=f"call-{turn}-{position}")
                 for position, (function, args) in enumerate(planned)]
        message = {"role": "assistant", "content": [{"type": "text", "content": "done"}], "tool_calls": calls}
        return query, runtime, env, [*messages, message], extra_args


def tool_texts(messages):
    return [get_text_content_as_str(message["content"]) for message in messages if message["role"] == "tool"]
