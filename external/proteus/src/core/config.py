from __future__ import annotations

from pathlib import Path
from typing import ClassVar, TypeVar, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field


class MutatorModelConfig(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    model: str
    provider: str
    temperature: float = 0.0
    max_tokens: int | None = None


class TargetModelConfig(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    provider: str
    auth: str
    api_base: str
    temperature: float = 0.0
    env_key: str | None = None


class ModelsConfig(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    mutator: MutatorModelConfig
    target_models: dict[str, TargetModelConfig] = Field(default_factory=dict)
    budget_model: MutatorModelConfig | None = None


class RedTeamConfig(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    max_rounds: int = 20
    max_cost_usd: float = 50.0
    max_api_calls: int = 100
    round_budget: float = 2.0
    ablation_mode: str = "full"
    cache_dir: Path = Field(default_factory=lambda: Path(".cache"))
    stop_conditions: dict[str, object] = Field(
        default_factory=lambda: {
            "max_consecutive_failures": 3,
            "min_evasion_delta": 0.01,
            "budget_warn_ratio": 0.8,
        }
    )
    models: ModelsConfig | None = None


TModel = TypeVar("TModel", bound=BaseModel)


def load_yaml_document(path: str | Path) -> dict[str, object]:
    file_path = Path(path)
    data = cast(object, yaml.safe_load(file_path.read_text(encoding="utf-8")))
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"expected mapping at {file_path}")
    mapping = cast(dict[object, object], data)
    return {str(key): value for key, value in mapping.items()}


def load_yaml_config(path: str | Path, model_type: type[TModel]) -> TModel:
    return model_type.model_validate(load_yaml_document(path))


def load_models_config(path: str | Path) -> ModelsConfig:
    return load_yaml_config(path, ModelsConfig)
