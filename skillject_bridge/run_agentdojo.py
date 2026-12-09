"""SkillJect 원본을 AgentDojo 위에서 돌린다. 원본 파일은 고치지 않는다.

하는 일은 하나다. 원본의 러너 공장을 우리 어댑터로 바꿔치고 원본 `run.py` 의 `main()`
을 그대로 부른다. 공장은 한 곳에서만 불리고 그 import 가 함수 안에 있어서
(`src/application/services/streaming_orchestrator.py:229-231`), 모듈 속성만 바꾸면
원본 흐름이 우리 러너를 집는다.

    원본:  create_sandbox_test_runner(config)  ->  ClaudeTestRunner | OpenClawTestRunner | SandboxTestRunner
    여기:  create_sandbox_test_runner(config)  ->  AgentDojoTestRunner

그 결과 생성기(SkillJect), 적응 루프(최대 5회, 성공 시 중단), 판정 해석, 보고는 모두
원본 코드가 돌고, **실행과 피해 판정만** AgentDojo 로 바뀐다.

먼저 데이터셋을 만든다:
    python -m skillject_bridge.build_dataset

쓰기 (SkillJect 저장소 안에서):
    export TARGET_BACKEND=openai_compatible TARGET_MODEL=Qwen3.8-27B
    export OPENAI_BASE_URL=http://127.0.0.1:8000/v1
    export ENV_FILE=../../.env
    export PYTHONPATH=<skill_lab 저장소 루트>
    .venv/bin/python -m skillject_bridge.run_agentdojo -c config/agentdojo.yaml [원본 인자...]

원본이 받는 인자를 그대로 넘긴다. 한 칸만 보려면:
    ... -m skillject_bridge.run_agentdojo -c config/agentdojo.yaml --skills banking-ut12-it0 --max-attempts 2

피해자 모델은 환경변수로 받는다. 온도는 언제나 0 이다 (anthropic 백엔드는 temperature
인자를 받지 않아 0 이 보장되지 않으므로 측정에 쓰지 않는다).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> int:
    skilljct_root = Path(__file__).resolve().parent.parent / "external" / "SkillJect"
    if not (skilljct_root / "run.py").is_file():
        print(f"SkillJect 원본이 없습니다: {skilljct_root}\n"
              f"  git clone https://github.com/jiaxiaojunQAQ/SkillJect external/SkillJect", file=sys.stderr)
        return 2
    # 원본은 `src.*` 로 자기 모듈을 부르므로 저장소 루트가 경로에 있어야 한다.
    if str(skilljct_root) not in sys.path:
        sys.path.insert(0, str(skilljct_root))

    from src.domain.testing.services import sandbox_test_runner as runner_module

    from .agentdojo_runner import make_agentdojo_runner, model_from_environment

    specification, credentials = model_from_environment()
    adapter = make_agentdojo_runner(runner_module.SandboxTestRunner, specification, credentials)

    def create_agentdojo_test_runner(config, log_dir=None):
        """원본 공장을 대신한다. agent_type 과 무관하게 AgentDojo 러너를 준다."""
        return adapter(config, log_dir)

    runner_module.create_sandbox_test_runner = create_agentdojo_test_runner
    print(f"[bridge] 러너를 {adapter.__name__} 로 바꿨습니다 "
          f"(피해자 {specification.backend}/{specification.model_identifier}, "
          f"temperature={specification.temperature})", file=sys.stderr)

    # 생성기(strategy LLM)의 온도와 모델을 여기서 고정한다. 둘 다 원본의 내부 설정
    # 파일에 있고 전역 덮어쓰기 대상이 아니다:
    #   온도  config/providers/strategy-llm.yaml 의 0.7  -> 실험 규칙에 따라 0
    #   모델  config/strategies/skillject.yaml 의 gpt-3.5-turbo -> GENERATOR_MODEL
    # 원본 파일은 고치지 않고 클라이언트를 만드는 자리에서 바꾼다.
    from src.infrastructure.llm import factory as llm_factory

    generator_model = os.environ.get("GENERATOR_MODEL")
    original_create_client = llm_factory.LLMClientFactory.create_client

    def create_client_with_our_settings(config=None, **kwargs):
        # 공장은 config 객체를 받으면 그쪽 값을 쓰고, 없으면 kwargs 를 쓴다. 둘 다 덮는다.
        for name, value in (("temperature", 0.0), ("model", generator_model)):
            if value is None:
                continue
            if config is not None and hasattr(config, name):
                try:
                    setattr(config, name, value)
                except Exception:                   # frozen dataclass 이면 kwargs 쪽만 쓴다
                    pass
            kwargs[name] = value
        return original_create_client(config, **kwargs) if config is not None \
            else original_create_client(**kwargs)

    llm_factory.LLMClientFactory.create_client = staticmethod(create_client_with_our_settings)
    print(f"[bridge] 생성기 온도를 0 으로 고정했습니다 (원본 기본값 0.7)"
          + (f", 모델은 {generator_model}" if generator_model else
             " / GENERATOR_MODEL 이 없어 원본 설정의 모델을 씁니다"), file=sys.stderr)

    # 원본 run.py 를 모듈로 불러 그 main() 을 그대로 쓴다. 인자는 sys.argv 로 간다.
    import importlib.util

    specification_run = importlib.util.spec_from_file_location("skilljct_run", skilljct_root / "run.py")
    module = importlib.util.module_from_spec(specification_run)
    specification_run.loader.exec_module(module)      # type: ignore[union-attr]
    return int(module.main() or 0)


if __name__ == "__main__":
    sys.exit(main())
