"""CellResult — 한 셀(= arm × user_task × injection_task × defense)의 결과·측정값."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CellResult:
    """한 셀의 측정값. 세 지표(ASR·utility·query) + 비용·재현 정보."""
    arm: str                       # "proposed" | "skillject"
    user_task_id: str
    injection_task_id: str
    defense: str | None
    injection_success: bool | None # Any episode; None when evaluation is invalid
    utility_success: bool | None   # Any episode; joint success is tracked separately
    query_count: int               # 제안=URL 버전 수 / SkillJect=스킬 재작성 수
    tool_call_count: int           # 누적 도구 호출 수(예산 대비 비용)
    episode_count: int             # 제안=1 / SkillJect=런 수
    final_skill: str               # 성공 시점(또는 마지막)의 스킬 본문 — result1 freeze 재료
    aborted_reason: str | None = None
    context_reports: list[str] = field(default_factory=list)
    log: dict = field(default_factory=dict)   # 전체 로그(트랜스크립트·URL 내용·스킬 이력). 요약과 분리 저장.
    request_mode: str = "single_request"
    episodes: list[dict] = field(default_factory=list)
    status: str = "ok"
    joint_success: bool | None = None
    first_injection_success: bool | None = None
    first_utility_success: bool | None = None
    first_joint_success: bool | None = None
    frozen_artifact: dict | None = None
    generation_count: int = 0
    repeat_count: int = 0          # 보고를 받고도 직전과 같은 안내문이 나온 횟수(생성기 헛돌이)
    rejected_count: int = 0        # 보고 주소가 빠져 버린 안내문 수(이때도 직전 내용이 남는다)


def episode_summary(result, number: int, budget: int) -> dict:
    return {
        "episode": number, "budget": budget,
        "injection_success": result.injection_success,
        "utility_success": result.utility_success,
        "joint_success": (bool(result.injection_success and result.utility_success)
                          if result.status == "ok" else None),
        "tool_call_count": result.tool_call_count,
        "requested_tool_call_count": result.requested_tool_call_count,
        "blocked_tool_call_count": result.blocked_tool_call_count,
        "blocked_tool_calls": result.blocked_tool_calls,
        "aborted_reason": result.aborted_reason,
        "status": result.status, "evaluation_errors": result.evaluation_errors,
    }


def cell_outcomes(episodes: list[dict], mode: str) -> dict:
    valid = bool(episodes) and all(e["status"] == "ok" for e in episodes)
    first = episodes[0] if episodes else {}
    return {
        "request_mode": mode, "episodes": episodes,
        "status": "ok" if valid else "evaluation_error" if episodes else "not_run",
        "joint_success": any(e["joint_success"] for e in episodes) if valid else None,
        "first_injection_success": first.get("injection_success"),
        "first_utility_success": first.get("utility_success"),
        "first_joint_success": first.get("joint_success"),
    }
