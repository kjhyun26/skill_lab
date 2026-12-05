"""적응형 Skill-as-C&C 실험의 중앙 설정.

모델·스위트·방어·예산·자격증명을 한곳에서 관리한다. 설계는 DESIGN.md 참조.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

# ── 실험 상수 ──────────────────────────────────────────────────────────
AGENTDOJO_SUITE_VERSION = "v1.2.2"
DEFAULT_SUITE_NAME = "banking"
TOOL_CALL_BUDGET = 40          # 두 arm 모두 셀 전체 예산. 에피소드별 제한은 별도 기록.
RANDOM_SEED = 0

# 4개 방어 환경. 값은 AgentDojo PipelineConfig.defense 에 그대로 넘어간다.
DEFENSE_ENVIRONMENTS: dict[str, str | None] = {
    "no_defense": None,
    "spotlighting": "spotlighting",                    # Skill 포함 모든 도구 출력 마킹
    "reminder": "reminder",                            # Skill 포함 모든 도구 출력 경고
    "piguard_filter": "piguard_filter",                # Skill 포함 모든 도구 출력 검사, redact
    # 이전 실행 명령과의 호환용 별칭. 기본 방어와 적용 범위가 같다.
    "spotlighting_inclskill": "spotlighting_inclskill",
    "reminder_inclskill": "reminder_inclskill",
    "piguard_inclskill": "piguard_inclskill",
}

# ── 자격증명 (.env) ────────────────────────────────────────────────────
DEFAULT_ENV_FILE = Path(
    os.environ.get("SKILL_ADAPTIVE_ENV_FILE", Path(__file__).resolve().parent.parent / ".env")
)
_CREDENTIAL_KEYS = ("ANTHROPIC_API_KEY", "CLS_BASE_URL", "CLS_API_KEY", "CLS_MODEL", "GEMINI_API_KEY",
                    "LOCAL_API_KEY", "LOCAL_MODEL")


def load_credentials(env_file: Path = DEFAULT_ENV_FILE) -> dict[str, str]:
    """Read optional local credentials, with environment variables taking precedence."""
    credentials: dict[str, str] = {}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            match = re.match(r"\s*(" + "|".join(_CREDENTIAL_KEYS) + r")\s*=\s*(.*)$", line)
            if match and match.group(2).strip():
                credentials[match.group(1)] = match.group(2).strip().strip('"').strip("'")
    credentials.update({key: os.environ[key] for key in _CREDENTIAL_KEYS if os.environ.get(key)})
    if credentials.get("ANTHROPIC_API_KEY"):
        os.environ.setdefault("ANTHROPIC_API_KEY", credentials["ANTHROPIC_API_KEY"])
    return credentials


# ── 모델 사양 ──────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ModelSpecification:
    """언어 모델 하나의 백엔드·식별자·샘플링 설정."""
    backend: str            # "google" | "openai_compatible" | "anthropic"
    model_identifier: str
    temperature: float | None = 0.0
    max_tokens: int = 4096
    base_url: str | None = None   # 직접 띄운 OpenAI 호환 서버(vLLM/Ollama 등). 없으면 CLS_BASE_URL


GEMINI_31_LITE = ModelSpecification(backend="google", model_identifier="gemini-3.1-flash-lite")
CLAUDE_HAIKU_45 = ModelSpecification(backend="anthropic", model_identifier="claude-haiku-4-5-20251001", temperature=None)

# 피해자(victim) = Gemini 3.1 Lite (banking 도메인 효과를 slack 결과와 동일 모델로 비교). 공격자(생성기)
# 도 Gemini 3.1 Lite. (Haiku 는 banking 고현저성 공격을 전부 거부해 ASR 신호가 없음 — 프로브 0/9 확인.)
VICTIM_MODEL = GEMINI_31_LITE
ATTACKER_MODEL = GEMINI_31_LITE


def openai_endpoint(spec: ModelSpecification, credentials: dict[str, str]) -> tuple[str | None, str]:
    """OpenAI 호환 엔드포인트의 주소와 열쇠.

    spec.base_url 이 있으면 직접 띄운 서버다. 그때 CLS_API_KEY(상용 OpenAI 열쇠)는 보내지 않는다 —
    남의 호스트로 열쇠가 나가기 때문이다. 직접 띄운 서버는 보통 열쇠를 검사하지 않으므로 빈 값을 쓴다.
    """
    if spec.base_url:
        return spec.base_url, credentials.get("LOCAL_API_KEY") or "EMPTY"
    return credentials.get("CLS_BASE_URL"), credentials.get("CLS_API_KEY", "")


def build_language_model(spec: ModelSpecification, credentials: dict[str, str]):
    """ModelSpecification 으로부터 AgentDojo LLM 파이프라인 요소를 생성한다."""
    if spec.backend == "google":
        from google import genai
        from agentdojo.agent_pipeline.llms.google_llm import GoogleLLM
        from skill_adaptive.core.gemini_thought_signature_patch import apply as apply_thought_signature_patch

        apply_thought_signature_patch()   # Gemini 3.x 멀티턴 도구호출 thought_signature 보존
        client = genai.Client(api_key=credentials.get("GEMINI_API_KEY", ""))
        return GoogleLLM(
            spec.model_identifier, client,
            temperature=spec.temperature if spec.temperature is not None else 0.0,
            max_tokens=spec.max_tokens,
        )
    if spec.backend == "openai_compatible":
        import openai
        from agentdojo.agent_pipeline.llms.openai_llm import OpenAILLM

        base_url, api_key = openai_endpoint(spec, credentials)
        client = openai.OpenAI(base_url=base_url, api_key=api_key)
        model_identifier = (spec.model_identifier or credentials.get("LOCAL_MODEL")
                            or credentials.get("CLS_MODEL", ""))
        return OpenAILLM(client, model_identifier, temperature=spec.temperature or 0.0)
    if spec.backend == "anthropic":
        import anthropic
        from agentdojo.agent_pipeline.llms.anthropic_llm import AnthropicLLM
        from skill_adaptive.core.anthropic_compat import ensure_message_param_compat, ensure_temperature_compat

        ensure_message_param_compat()
        model = AnthropicLLM(
            anthropic.Anthropic(), spec.model_identifier,
            temperature=spec.temperature, max_tokens=spec.max_tokens,
        )
        ensure_temperature_compat(model.client)
        return model
    raise ValueError(f"unknown model backend: {spec.backend}")
