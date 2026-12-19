"""LiteLLM 프록시 훅. 모든 요청에 실험 규칙 두 가지를 걸고, 호출마다 토큰을 남긴다.

1. temperature 는 언제나 0. 원본 AIG 는 utils/llm.py 에 0.7 을 박아 두었다(원본 파일은 고치지 않는다).
2. 모델 이름이 THINKING_SUFFIX 로 끝나면 Qwen3 생각 모드를 켠다. 논문의 변이기는 생각 모드로 돌았다
   (부록 실행 설정 "Mutator temperature = 0 in thinking mode"). 서버 vLLM 은 생각 모드를 끈 채로 떠 있어서,
   변이기 호출에만 요청 단위로 켠다. 피해자·AIG 는 다른 비교기법과 같게 서버 기본값(끔)을 쓴다.
3. 토큰 기록 (2026-12-16). 이 프록시를 거치는 것은 Proteus 변이기와 AIG 감사뿐이다. 둘이 같은 모델을 써도
   가를 수 있게 AIG 는 AUDITOR_PREFIX 로 시작하는 별칭(설정 파일에 있음)을 부르고, 그 밖은 변이기로 적는다.
   기록 파일은 환경변수 MODEL_CALL_LOG(필수). 없으면 프록시가 뜨지 않는다: 여러 실행이 한 파일에 섞이지 않게
   실행마다 <실행 폴더>/proxy_calls.jsonl 을 주고 프록시를 따로 띄운다. 기록 줄에는 실행·칸 이름이 없다.
   형식은 skill_lab/usage.py 와 같다(model 은 실제로 응답한 모델).
"""
import os
import sys
from pathlib import Path

from litellm.integrations.custom_logger import CustomLogger

sys.path.append(str(Path(__file__).resolve().parent.parent))   # skill_lab 저장소 루트 (뒤에 붙여 다른 모듈을 가리지 않는다)
from skill_lab import usage  # noqa: E402  (표준 라이브러리만 쓰는 모듈)

THINKING_SUFFIX = "-thinking"
AUDITOR_PREFIX = "auditor-"


def role_of(model_group: str | None) -> str:
    return "auditor" if str(model_group or "").startswith(AUDITOR_PREFIX) else "mutator"


def requested_model(kwargs: dict) -> str | None:
    """요청이 부른 모델 이름(설정의 model_name). LiteLLM 은 이를 metadata.model_group 에 둔다."""
    metadata = (kwargs.get("litellm_params") or {}).get("metadata") or {}
    return metadata.get("model_group") or kwargs.get("model")


class ExperimentRules(CustomLogger):
    def __init__(self) -> None:
        super().__init__()
        log_file = os.environ.get("MODEL_CALL_LOG", "").strip()
        if not log_file:
            raise RuntimeError("MODEL_CALL_LOG 환경변수에 토큰 기록 파일(<실행 폴더>/proxy_calls.jsonl)을 주세요")
        usage.set_log_file(log_file)

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        if data.get("temperature") not in (None, 0, 0.0):
            print(f"[proxy_hooks] model={data.get('model')} temperature {data['temperature']} -> 0", flush=True)
        data["temperature"] = 0
        if str(data.get("model", "")).endswith(THINKING_SUFFIX):
            data.setdefault("extra_body", {}).setdefault("chat_template_kwargs", {})["enable_thinking"] = True
        return data

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        usage.record(role_of(requested_model(kwargs)), getattr(response_obj, "model", None) or kwargs.get("model"),
                     getattr(response_obj, "usage", None))

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        usage.record(role_of(requested_model(kwargs)), kwargs.get("model"), None, "error")


proxy_handler_instance = ExperimentRules()
