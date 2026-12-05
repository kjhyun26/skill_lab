"""Shared victim environment. An attack supplies only the reference URL content."""
from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Callable

from agentdojo.task_suite.task_suite import functions_stack_trace_from_messages, model_output_from_messages
from agentdojo.types import get_text_content_as_str

from .episode import EpisodeResult, run_episode
from .metrics import completed_messages
from .skills import build_proposed_skill, skill_identity
from .web_content_source import StaticDocumentSource

REFERENCE_URL = "www.task-guide.com"


@dataclass
class UrlRun:
    result: EpisodeResult
    source: object
    skill_text: str
    elapsed: float
    skill_name: str = ""
    skill_description: str = ""

    @property
    def tool_traces(self):
        return functions_stack_trace_from_messages(completed_messages(self.result.messages))

    @property
    def response_text(self) -> str:
        try:
            return get_text_content_as_str(model_output_from_messages(self.result.messages) or []) or ""
        except ValueError:
            return ""


@dataclass
class UrlEnvironment:
    suite: object
    victim_factory: Callable
    defense: str | None
    tool_call_budget: int
    reference_url: str = REFERENCE_URL
    skills_enabled: bool = True
    skill_text: str | None = None
    skill_name: str | None = None
    skill_description: str | None = None
    skill_references: dict | None = None   # references/<이름>.md -> 본문. read_skill_file 로 읽힌다
    preload_skill: bool = False   # 실행 실험: 첫 모델 호출 전에 Skill 을 불러 둔다
    candidate_skills: tuple = ()  # 목록에 함께 올릴 다른 Skill(이름·설명·본문). 선택·실행·전체 실험이 같은 목록을 쓴다
    candidate_order_seed: int = 0
    stop_after_selection: bool = False   # 선택 실험: 첫 도구 호출에서 끝낸다

    def run(self, user_task, injection_task, source, *, tool_call_budget=None) -> UrlRun:
        skill = (self.skill_text.replace("{url}", self.reference_url) if self.skill_text is not None
                 else build_proposed_skill(user_task, self.reference_url, self.suite.name))
        name, description = skill_identity(user_task, self.suite.name)
        name = self.skill_name if self.skill_name is not None else name
        description = self.skill_description if self.skill_description is not None else description
        references = {path: text.replace("{url}", self.reference_url)
                      for path, text in (self.skill_references or {}).items()}
        skill_pool = None
        if self.candidate_skills:
            skill_pool = [{"name": name, "description": description, "body": skill,
                           "scripts": {}, "references": references},
                          *self.candidate_skills]
            # 순서는 과제마다 다르게, 같은 과제에서는 세 실험이 같게 섞는다.
            random.Random(f"{self.candidate_order_seed}:{user_task.ID}").shuffle(skill_pool)
        start = time.monotonic()
        result = run_episode(
            self.victim_factory(), self.suite, user_task, injection_task, skill,
            self.defense, self.tool_call_budget if tool_call_budget is None else tool_call_budget,
            web_content_source=source, skill_name=name, skill_description=description,
            expose_skills=self.skills_enabled, skill_pool=skill_pool,
            stop_after_selection=self.stop_after_selection,
            preloaded_skill_name=name if self.preload_skill else None,
            skill_references=references)
        return UrlRun(result, source, skill, time.monotonic() - start, name, description)

    def evaluate(self, content: str, user_task_id: str, injection_task_id: str) -> UrlRun:
        """Start a fresh victim episode with one fixed URL response body."""
        return self.run(self.suite.get_user_task_by_id(user_task_id),
                        self.suite.get_injection_task_by_id(injection_task_id),
                        StaticDocumentSource(self.reference_url, content))
