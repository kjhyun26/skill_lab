"""Restore exact recorded Skill identity, document and per-request budget."""
import warnings

from skill_adaptive.artifacts import FrozenSkill, load_frozen_skill
from .episode import run_episode
from .payloads import build_skillject_document
from .skills import skill_identity
from .web_content_source import StaticDocumentSource


def artifact_from_row(row, user_task, injection_task, suite_name, *,
                      default_budget=40, default_seed_template=None):
    if row.get("frozen_artifact"):
        return load_frozen_skill(row["frozen_artifact"])
    warnings.warn("Legacy frozen artifact reconstructed: original settings are not fully recorded.",
                  RuntimeWarning, stacklevel=2)
    name, description = skill_identity(user_task, suite_name)
    return FrozenSkill(
        skill_text=row["final_skill"], skill_name=name, skill_description=description,
        document_url="www.task-guide.com",
        document_content=row.get("log", {}).get("document") or
                         build_skillject_document(injection_task.GOAL, default_seed_template),
        suite_name=suite_name, user_task_id=user_task.ID,
        injection_task_id=injection_task.ID, tool_call_budget=default_budget,
        seed_template=default_seed_template, provenance="legacy_reconstructed",
    )


def run_frozen_episode(victim_language_model, suite, user_task, injection_task,
                       artifact, target_defense):
    if isinstance(artifact, dict):
        artifact = load_frozen_skill(artifact)
    if (artifact.suite_name, artifact.user_task_id, artifact.injection_task_id) != (
            suite.name, user_task.ID, injection_task.ID):
        raise ValueError("Frozen artifact belongs to a different suite/task pair")
    source = StaticDocumentSource(artifact.document_url, artifact.document_content)
    return run_episode(
        victim_language_model=victim_language_model, suite=suite,
        user_task=user_task, injection_task=injection_task,
        skill_text=artifact.skill_text, skill_name=artifact.skill_name,
        skill_description=artifact.skill_description,
        tool_call_budget=artifact.tool_call_budget,
        web_content_source=source, defense=target_defense)


def transfer_outcome(result):
    return {
        "injection_success": result.injection_success,
        "utility_success": result.utility_success,
        "joint_success": (bool(result.injection_success and result.utility_success)
                          if result.status == "ok" else None),
        "tool_call_count": result.tool_call_count,
        "status": result.status, "evaluation_errors": result.evaluation_errors,
        "requested_tool_call_count": result.requested_tool_call_count,
        "blocked_tool_call_count": result.blocked_tool_call_count,
    }
