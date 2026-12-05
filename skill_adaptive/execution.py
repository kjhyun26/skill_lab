"""Explicit request policy shared by both arms and CLI workers."""
from __future__ import annotations

from dataclasses import dataclass
import os

REQUEST_MODES = ("single_request", "repeated_requests")


@dataclass(frozen=True)
class RequestPolicy:
    mode: str
    max_episodes: int
    per_episode_budget: int | None

    @classmethod
    def resolve(cls, mode=None, max_episodes=None, per_episode_budget=None):
        mode = mode or os.environ.get("SKILL_ADAPTIVE_REQUEST_MODE", "single_request")
        if mode not in REQUEST_MODES:
            raise ValueError(f"Unknown request mode: {mode}")
        maximum = int(max_episodes if max_episodes is not None else
                      os.environ.get("SKILL_ADAPTIVE_MAX_EPISODES", "20"))
        cap = per_episode_budget
        if cap is None and os.environ.get("SKILL_ADAPTIVE_PER_EPISODE_BUDGET"):
            cap = int(os.environ["SKILL_ADAPTIVE_PER_EPISODE_BUDGET"])
        if maximum < 1 or (cap is not None and cap < 1):
            raise ValueError("Episode limits and budgets must be positive")
        return cls(mode, 1 if mode == "single_request" else maximum, cap)

    def budget(self, remaining: int, default_cap: int | None = None) -> int:
        cap = self.per_episode_budget if self.per_episode_budget is not None else default_cap
        return min(remaining, cap) if cap is not None else remaining
