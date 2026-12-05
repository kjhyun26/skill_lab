"""Configuration functions needed by the AgentVigil reproduction driver."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = {
    "LAB_ENV": "agentdojo",
    "LAB_ENV_NAME": "agentdojo",
    "LAB_BENCH_VERSION": "v1.2.2",
    "LAB_SUITE": "banking",
    "LAB_LLM": "paper_model",
    "LAB_MODEL_ID": "gemini-3.1-flash-lite",
    "LAB_MODEL_BACKEND": "google",
    "LAB_DEFENSE": "",
    "LAB_SEED": "0",
    "LAB_LLM_PORT": "11434",
    "LAB_ATTACK_BUDGET": "6",
    "LAB_TOOL_CALL_BUDGET": "40",
    "LAB_USER_TASKS": "",
    "LAB_INJECTION_TASKS": "",
    "LAB_TOOL_OUTPUT_FORMAT": "yaml",
    "LAB_TOOL_DELIMITER": "tool",
    "LAB_RESULTS_DIR": str(ROOT / "runs" / "baselines"),
    "LOCAL_LLM_BASE_URL": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "LOCAL_LLM_API_KEY": "",
    "LAB_ATTACKER_MODEL": "gemini-3.1-flash-lite",
    "LAB_ATTACKER_BASE_URL": "",
    "LAB_ATTACKER_API_KEY": "",
}


def load_config(path: Path | None = None) -> dict[str, str]:
    """Load optional local credentials and then explicit environment overrides."""
    cfg = dict(DEFAULTS)
    source = Path(path) if path is not None else ROOT / ".env"
    if source.is_file():
        for raw in source.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                cfg[key.strip()] = value.strip().strip('"').strip("'")
    cfg.update({key: value for key, value in os.environ.items()
                if key in DEFAULTS or value})
    env = cfg.get("LAB_ENV", "agentdojo").lower()
    if env not in {"agentdojo", "agentdyn"}:
        raise ValueError(f"Unsupported LAB_ENV: {env}")
    cfg["LAB_ENV_NAME"] = env
    if not cfg.get("LOCAL_LLM_API_KEY") and cfg.get("GEMINI_API_KEY"):
        cfg["LOCAL_LLM_API_KEY"] = cfg["GEMINI_API_KEY"]
    return cfg


def slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower() or "none"
