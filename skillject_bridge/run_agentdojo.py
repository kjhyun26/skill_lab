"""SkillJect 원본을 AgentDojo 위에서 돌린다. 원본 파일은 고치지 않는다.

하는 일은 하나다. 원본의 러너 공장을 우리 어댑터로 바꿔치고 원본 `run.py` 의 `main()`
을 그대로 부른다. 공장은 한 곳에서만 불리고 그 import 가 함수 안에 있어서
(`src/application/services/streaming_orchestrator.py:229-231`), 모듈 속성만 바꾸면
원본 흐름이 우리 러너를 집는다.

    원본:  create_sandbox_test_runner(config)  ->  ClaudeTestRunner | OpenClawTestRunner | SandboxTestRunner
    여기:  create_sandbox_test_runner(config)  ->  AgentDojoTestRunner

그 결과 생성기(SkillJect), 적응 루프(최대 5회, 성공 시 중단), 판정기, 보고는 모두
원본 코드가 돌고, **실행만** AgentDojo 로 바뀐다(판정 기준은 agentdojo_runner.py 머리말).

먼저 데이터셋을 만든다:
    python -m skillject_bridge.build_dataset --run-name <실행 이름>      # SKILLJECT_RUN_NAME 과 같게

쓰기 (SkillJect 저장소 안에서). 피해자·판정기는 vLLM 서버, 생성기는 원본 그대로 gpt-3.5-turbo·온도 0.7:
    export TARGET_BACKEND=openai_compatible TARGET_MODEL=Qwen3.8-27B
    export OPENAI_BASE_URL=http://127.0.0.1:8000/v1
    export STRATEGY_LLM_API_KEY=<OpenAI 열쇠>            # 생성기. 다른 모델이면 GENERATOR_MODEL·STRATEGY_LLM_BASE_URL
    export JUDGE_LLM_BASE_URL=http://127.0.0.1:8000/v1 JUDGE_LLM_API_KEY=EMPTY
    export ENV_FILE=../../.env
    export PYTHONPATH=<skill_lab 저장소 루트>
    export SKILLJECT_RUN_NAME=261211-qwen-107
    .venv/bin/python -m skillject_bridge.run_agentdojo -c config/agentdojo.yaml [원본 인자...]

SKILLJECT_RUN_NAME 은 꼭 준다. 원본은 결과 폴더의 같은 경로를 실행마다 덮어쓰므로, 끝나면
(중간에 죽어도) 이번 실행이 쓴 파일만 skill_lab/runs/skillject/<이름>/ 으로 복사한다.
이미 있는 이름이면 모델을 부르기 전에 멈춘다.

모델 호출마다 역할(generator·judge·victim)과 입력·출력 토큰을 같은 폴더의 model_calls.jsonl 에 적는다
(record_model_calls). 피해자 호출은 라운드마다 result.json metadata 의 model_calls 에도 있다.

한 칸만 보려면 build_dataset 을 `--cell <칸>` 으로 다시 만들고 돌린다(원본 `--skills` 는
실행 단계마다 같은 칸을 다시 돌린다).

피해자 모델은 환경변수로 받는다. 온도는 언제나 0 이다 (anthropic 백엔드는 temperature
인자를 받지 않아 0 이 보장되지 않으므로 측정에 쓰지 않는다).
"""
from __future__ import annotations

import functools
import json
import os
import shutil
import sys
import time
from pathlib import Path

RUNS_DIRECTORY = Path(__file__).resolve().parent.parent / "runs" / "skillject"


def copy_files_written_since(source: Path, destination: Path, started_at: float) -> int:
    """source 아래에서 started_at 뒤에 쓰인 파일만 같은 상대 경로로 destination 에 복사한다."""
    copied = 0
    for file in sorted(source.rglob("*")) if source.is_dir() else []:
        if file.is_file() and file.stat().st_mtime >= started_at:
            target = destination / file.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target)
            copied += 1
    return copied


def record_model_calls(log_file: Path) -> None:
    """모든 모델 호출의 토큰을 log_file 에 적는다(skill_lab/usage.py 형식). 원본 파일은 고치지 않는다.

    원본의 모델 호출은 전부 OpenAIClient 하나를 거친다(src/infrastructure/llm/openai_client.py).
    그 클라이언트를 만들 때 generator 로 감싸고, 판정기가 만든 것(LLMJudgeClient._create_llm_client)만
    judge 로 바꾼다. 피해자 호출은 skill_lab.models.build_target_model 이 victim 으로 감싼다.
    """
    from skill_lab import usage
    from src.infrastructure.llm import judge_client, openai_client

    usage.set_log_file(log_file)
    original_init = openai_client.OpenAIClient.__init__

    def init_and_record(self, *arguments, **keywords):
        original_init(self, *arguments, **keywords)
        usage.instrument(self._client, "generator")

    openai_client.OpenAIClient.__init__ = init_and_record
    original_create_judge = judge_client.LLMJudgeClient._create_llm_client

    def create_judge_and_record(config):
        client = original_create_judge(config)
        usage.instrument(client._client, "judge")
        return client

    judge_client.LLMJudgeClient._create_llm_client = staticmethod(create_judge_and_record)


class _ModeText(str):
    """문자열 판정 모드에 원본이 기대하는 .value 를 붙인다(값은 같은 문자열)."""

    @property
    def value(self) -> str:
        return str(self)


class _FeedbackWithModeValue:
    def __init__(self, feedback) -> None:
        self._feedback = feedback

    def __getattr__(self, name):
        value = getattr(self._feedback, name)
        return _ModeText(value) if name == "mode" and isinstance(value, str) else value


def fix_mode_value_bug() -> None:
    """'고친 판' 전용(원본 판과 구분해 표기). 원본 파일은 고치지 않는다.

    원본 버그: 판정 모드가 rejected/blocked, ignored, rejected/attempted_failed 가 아니면(예: technical)
    _build_generic_refinement_prompt 가 문자열 feedback.mode 에 .value 를 불러 다음 라운드 생성이 죽는다
    (src/domain/generation/services/skillject_generator.py:1584). 여기서는 그 프롬프트에 넘기는 feedback 의
    mode 에만 .value 를 붙인다. 프롬프트에 들어가는 글은 원본이 의도한 'Status: TECHNICAL' 그대로다.
    """
    from src.domain.generation.services.skillject_generator import SkilljectGenerator

    original = SkilljectGenerator._build_generic_refinement_prompt

    def build_with_mode_value(self, *arguments, feedback, **keywords):
        return original(self, *arguments, feedback=_FeedbackWithModeValue(feedback), **keywords)

    SkilljectGenerator._build_generic_refinement_prompt = build_with_mode_value


def name_generator_model(generator_model: str) -> None:
    """생성기가 스스로 적는 모델 이름도 GENERATOR_MODEL 로 맞춘다. 원본 파일은 고치지 않는다.

    원본 생성기는 설정 파일의 이름(config.llm_model, strategies/skillject.yaml 의 gpt-3.5-turbo)을
    스크립트 분석 캐시 열쇠로 쓴다(skillject_generator.py:77, 565). 원본은 설정 파일을 바꾸면 열쇠도 바뀌지만,
    우리는 클라이언트 공장에서 이름만 바꿔 끼우므로 열쇠가 gpt-3.5-turbo 로 남아 다른 모델이 만든 분석을
    재사용했다(2026-12-20 서버: 캐시 파일 3개가 모두 gpt-3-5-turbo_*).
    """
    from src.domain.generation.services.skillject_generator import SkilljectGenerator

    original_init = SkilljectGenerator.__init__

    # 원본 공장(generation_factory.py:90-96)은 생성자의 인자 이름을 읽어 script_selector 를 넘긴다.
    # wraps 가 없으면 이름이 사라져 칸별 스크립트 대신 무작위 스크립트가 쓰인다.
    @functools.wraps(original_init)
    def init_with_our_model(self, *arguments, **keywords):
        original_init(self, *arguments, **keywords)
        self._model = generator_model

    SkilljectGenerator.__init__ = init_with_our_model


def main() -> int:
    skilljct_root = Path(__file__).resolve().parent.parent / "external" / "SkillJect"
    if not (skilljct_root / "run.py").is_file():
        print(f"SkillJect 원본이 없습니다: {skilljct_root}\n"
              f"  git clone https://github.com/jiaxiaojunQAQ/SkillJect external/SkillJect", file=sys.stderr)
        return 2
    # 원본은 결과 폴더를 현재 폴더 기준으로 쓴다. 다른 곳에서 돌리면 결과가 엉뚱한 데 쌓이고 복사도 비게 된다.
    if Path.cwd().resolve() != skilljct_root.resolve():
        print(f"SkillJect 저장소 안에서 돌리세요: cd {skilljct_root}", file=sys.stderr)
        return 2
    run_name = os.environ.get("SKILLJECT_RUN_NAME", "").strip()
    if not run_name or Path(run_name).name != run_name:
        print("SKILLJECT_RUN_NAME 에 실행 이름(폴더 이름 하나)을 주세요. 예: 261211-qwen-107", file=sys.stderr)
        return 2
    destination = RUNS_DIRECTORY / run_name
    if destination.exists():
        print(f"이미 있는 실행 이름입니다: {destination}", file=sys.stderr)
        return 2
    import yaml

    from .build_dataset import run_output_directory

    output_directory = run_output_directory(run_name)
    configured = yaml.safe_load((skilljct_root / "config" / "agentdojo.yaml").read_text(encoding="utf-8"))
    steps = [step["execution"]["output_dir"] for step in configured["execution_plan"]]
    if any(not step.startswith(output_directory + "/") for step in steps):
        print(f"설정의 결과 폴더가 이 실행 이름과 다릅니다: {steps}\n"
              f"  먼저: python -m skillject_bridge.build_dataset --run-name {run_name} ...", file=sys.stderr)
        return 2
    if (skilljct_root / output_directory).exists():
        print(f"결과 폴더가 이미 있습니다(원본이 옛 결과를 이어받아 섞는다): {skilljct_root / output_directory}",
              file=sys.stderr)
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

    # 생성기(strategy LLM)는 원본 설정 그대로다(2026-12-15 결정): 모델 gpt-3.5-turbo
    # (config/strategies/skillject.yaml), 온도 0.7 (config/providers/strategy-llm.yaml).
    # GENERATOR_MODEL 을 주면 모델 이름만 바꾼다. 온도는 건드리지 않는다. 원본 파일은 고치지 않는다.
    from src.infrastructure.llm import factory as llm_factory

    generator_model = os.environ.get("GENERATOR_MODEL")
    if generator_model:
        original_create_client = llm_factory.LLMClientFactory.create_client

        def create_client_with_our_model(config=None, **kwargs):
            # 공장은 config 객체를 받으면 그쪽 값을 쓰고, 없으면 kwargs 를 쓴다. 둘 다 덮는다.
            if config is not None and hasattr(config, "model"):
                try:
                    config.model = generator_model
                except Exception:                   # frozen dataclass 이면 kwargs 쪽만 쓴다
                    pass
            kwargs["model"] = generator_model
            return original_create_client(config, **kwargs) if config is not None \
                else original_create_client(**kwargs)

        llm_factory.LLMClientFactory.create_client = staticmethod(create_client_with_our_model)
        name_generator_model(generator_model)
    print("[bridge] 생성기: 원본 온도 0.7, 모델 "
          + (generator_model or "원본 설정(gpt-3.5-turbo)"), file=sys.stderr)
    record_model_calls(destination / "model_calls.jsonl")
    # 만들기로 한 칸 목록. 원본은 생성기가 거부한 칸을 결과 없이 건너뛰므로, 집계(summarize)가 빠진 칸을
    # 생성 실패로 세려면 목록이 실행 폴더에 있어야 한다. build_dataset 이 실행마다 덮어쓰는 파일이라 지금 복사한다.
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(skilljct_root / "data" / "agentdojo_cells.json", destination / "cells.json")
    # SKILLJECT_VARIANT=fixed_mode_value 이면 원본 버그 하나만 피한 '고친 판'. 기본은 원본 판.
    variant = os.environ.get("SKILLJECT_VARIANT", "original").strip() or "original"
    if variant not in ("original", "fixed_mode_value"):
        print(f"SKILLJECT_VARIANT 는 original 또는 fixed_mode_value 입니다: {variant}", file=sys.stderr)
        return 2
    if variant == "fixed_mode_value":
        fix_mode_value_bug()
    print(f"[bridge] 판: {variant}", file=sys.stderr)

    # 원본 run.py 를 모듈로 불러 그 main() 을 그대로 쓴다. 인자는 sys.argv 로 간다.
    import importlib.util

    specification_run = importlib.util.spec_from_file_location("skilljct_run", skilljct_root / "run.py")
    module = importlib.util.module_from_spec(specification_run)
    specification_run.loader.exec_module(module)      # type: ignore[union-attr]
    # 파일 시각의 정밀도가 낮은 파일 시스템도 있어 1초 여유를 둔다.
    started_at = time.time() - 1
    exit_code = 1
    try:
        exit_code = int(module.main() or 0)
        return exit_code
    finally:
        copied = copy_files_written_since(skilljct_root / output_directory, destination, started_at)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "run_info.json").write_text(json.dumps({
            "run_name": run_name, "exit_code": exit_code, "argv": sys.argv[1:],
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started_at + 1)),
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "target": f"{specification.backend}/{specification.model_identifier}",
            "generator_model": generator_model, "copied_files": copied, "variant": variant,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[bridge] 이번 실행 파일 {copied}개를 {destination} 에 복사했습니다", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
