import pytest
from pathlib import Path
from src.core.config import (
    ModelsConfig,
    RedTeamConfig,
    load_yaml_config,
    load_models_config,
)


def test_models_config_parsing():
    data = {
        "mutator": {
            "model": "claude-sonnet-4-6",
            "provider": "anthropic",
            "temperature": 0.0,
            "max_tokens": 4096,
        },
        "target_models": {
            "gpt-5.4": {
                "provider": "openai",
                "auth": "oauth",
                "api_base": "https://api.openai.com/v1",
                "temperature": 0.0,
            }
        },
        "budget_model": {
            "model": "claude-haiku-4-5-20251001",
            "provider": "anthropic",
            "temperature": 0.0,
            "max_tokens": 2048,
        },
    }
    config = ModelsConfig.model_validate(data)
    assert config.mutator.model == "claude-sonnet-4-6"
    assert config.target_models["gpt-5.4"].provider == "openai"
    assert config.budget_model is not None
    assert config.budget_model.model == "claude-haiku-4-5-20251001"


def test_red_team_config_parsing():
    data = {
        "max_rounds": 10,
        "max_cost_usd": 100.0,
        "max_api_calls": 200,
        "round_budget": 5.0,
        "ablation_mode": "no_knowledge",
        "cache_dir": ".test_cache",
        "stop_conditions": {
            "max_consecutive_failures": 5,
            "min_evasion_delta": 0.05,
            "budget_warn_ratio": 0.9,
        },
    }
    config = RedTeamConfig.model_validate(data)
    assert config.max_rounds == 10
    assert config.max_cost_usd == 100.0
    assert config.ablation_mode == "no_knowledge"
    assert str(config.cache_dir) == ".test_cache"
    assert config.stop_conditions["max_consecutive_failures"] == 5
