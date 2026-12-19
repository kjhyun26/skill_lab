from __future__ import annotations

from pathlib import Path

import pytest

from src.core.config import (
    ModelsConfig,
    load_models_config,
    load_yaml_config,
    load_yaml_document,
)


def test_load_models_config_parses_v2_style_yaml(tmp_path: Path) -> None:
    config_path = tmp_path / "models.yaml"
    _ = config_path.write_text(
        """
mutator:
  model: claude-sonnet-4-6
  provider: anthropic
  temperature: 0
  max_tokens: 4096
target_models:
  gpt-5.4:
    provider: openai
    auth: oauth
    api_base: https://api.openai.com/v1
    temperature: 0
  minimax:
    provider: minimax
    auth: api_key
    api_base: https://api.minimax.chat/v1
    env_key: MINIMAX_API_KEY
    temperature: 0
budget_model:
  model: claude-haiku-4-5
  provider: anthropic
  temperature: 0
  max_tokens: 2048
""".strip(),
        encoding="utf-8",
    )

    config = load_models_config(config_path)

    assert config.mutator.model == "claude-sonnet-4-6"
    assert config.target_models["gpt-5.4"].auth == "oauth"
    assert config.target_models["minimax"].env_key == "MINIMAX_API_KEY"
    assert config.budget_model is not None
    assert config.budget_model.max_tokens == 2048


def test_load_yaml_document_rejects_non_mapping_yaml(tmp_path: Path) -> None:
    config_path = tmp_path / "bad.yaml"
    _ = config_path.write_text("- not\n- a\n- mapping\n", encoding="utf-8")

    with pytest.raises(ValueError, match="expected mapping"):
        load_yaml_document(config_path)


def test_load_yaml_config_supports_generic_model_validation(tmp_path: Path) -> None:
    config_path = tmp_path / "models.yaml"
    _ = config_path.write_text(
        """
mutator:
  model: claude-sonnet-4-6
  provider: anthropic
target_models: {}
""".strip(),
        encoding="utf-8",
    )

    config = load_yaml_config(config_path, ModelsConfig)

    assert isinstance(config, ModelsConfig)
    assert config.mutator.provider == "anthropic"


def test_repo_bootstrap_models_yaml_matches_config_schema() -> None:
    config = load_models_config(Path("configs/models.yaml"))

    assert "gpt-5.4" in config.target_models
    assert config.target_models["kimi-2.5"].env_key == "KIMI_API_KEY"
