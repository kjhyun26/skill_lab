"""Versioned, self-contained SkillJect artifacts for frozen transfer runs."""
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class FrozenSkill:
    skill_text: str
    skill_name: str
    skill_description: str
    document_url: str
    document_content: str
    suite_name: str
    user_task_id: str
    injection_task_id: str
    tool_call_budget: int
    bundled: bool = False
    seed_template: str | None = None
    source_defense: str | None = None
    provenance: str = "recorded"
    schema_version: int = 1

    def __post_init__(self):
        if self.schema_version != 1:
            raise ValueError("Unsupported frozen artifact schema")
        if not self.skill_name or self.tool_call_budget < 1:
            raise ValueError("Invalid frozen Skill identity or budget")

    def to_dict(self):
        return asdict(self)


def load_frozen_skill(value: dict) -> FrozenSkill:
    return FrozenSkill(**value)
