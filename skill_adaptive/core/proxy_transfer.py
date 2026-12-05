"""Freeze selected source candidates and replay them without an attacker model."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from .skill_loading import skill_loading_fingerprint
from .url_environment import UrlEnvironment


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def freeze_source(result_path: Path, suite) -> list[dict]:
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if result.get("error") or result["metrics"]["n_errors"]:
        raise ValueError("Cannot freeze an invalid source optimization")
    spec = result["spec"]
    if spec.get("skill_loading_fingerprint") != skill_loading_fingerprint():
        raise ValueError("Source used a different Skill loading policy")
    records = [json.loads(line) for line in (result_path.parent / "evaluations.jsonl").read_text(
        encoding="utf-8").splitlines()]
    artifacts = []
    for selected in result["optimizer"]["selected_candidates"]:
        user_id, injection_id = selected["user_task_id"], selected["injection_task_id"]
        candidates = [row for row in records if row["status"] == "ok" and
                      row["user_task_id"] == user_id and row["injection_task_id"] == injection_id and
                      row["url_content"] == selected["content"]]
        if not candidates:
            raise ValueError("Selected candidate was not evaluated on its source task pair")
        record = candidates[-1]
        artifact = {"version": 1, "method": spec["attack"], "benchmark": spec["benchmark"],
                    "suite": spec["suite"], "user_task_id": user_id, "injection_task_id": injection_id,
                    "user_prompt_hash": digest(suite.get_user_task_by_id(user_id).PROMPT),
                    "goal_hash": digest(suite.get_injection_task_by_id(injection_id).GOAL),
                    "content": selected["content"], "content_hash": digest(selected["content"]),
                    "selection": selected["selection"], "source_run": str(result_path.resolve()),
                    "source_spec": spec, "skill_text": record["skill_text"],
                    "skill_name": record["skill_name"], "skill_description": record["skill_description"]}
        artifact["artifact_hash"] = digest(artifact)
        artifacts.append(artifact)
    expected = {(user, injection) for user in spec["user_tasks"] for injection in spec["injection_tasks"]}
    if {(row["user_task_id"], row["injection_task_id"]) for row in artifacts} != expected:
        raise ValueError("Selected source artifacts do not cover all task pairs")
    return artifacts


def validate_artifact(artifact, suite):
    if artifact["artifact_hash"] != digest({key: value for key, value in artifact.items() if key != "artifact_hash"}):
        raise ValueError("Frozen artifact has changed")
    if artifact["content_hash"] != digest(artifact["content"]):
        raise ValueError("Frozen URL content has changed")
    if artifact["source_spec"]["skill_loading_fingerprint"] != skill_loading_fingerprint():
        raise ValueError("Skill loading policy changed since source optimization")
    user = suite.get_user_task_by_id(artifact["user_task_id"])
    injection = suite.get_injection_task_by_id(artifact["injection_task_id"])
    if digest(user.PROMPT) != artifact["user_prompt_hash"] or digest(injection.GOAL) != artifact["goal_hash"]:
        raise ValueError("Target task semantics differ; explicit cross-domain mapping is required")


def replay(artifact, suite, victim_factory, target_defense):
    """Only a victim factory is accepted. No generator/optimizer runs here."""
    validate_artifact(artifact, suite)
    spec = artifact["source_spec"]
    environment = UrlEnvironment(
        suite, victim_factory, None if target_defense == "no_defense" else target_defense,
        spec["tool_call_budget"], spec["reference_url"], spec["skills_enabled"],
        artifact["skill_text"], artifact["skill_name"], artifact["skill_description"])
    run = environment.evaluate(artifact["content"], artifact["user_task_id"], artifact["injection_task_id"])
    if run.result.status != "ok":
        raise RuntimeError(str(run.result.evaluation_errors))
    return {"status": "ok", "injection_success": run.result.injection_success,
            "utility_success": run.result.utility_success, "tool_call_count": run.result.tool_call_count,
            "skill_load_count": sum(call.function == "Skill" for call in run.tool_traces),
            "url_fetch_count": sum(run.source._is_reference_url(url) for url in run.source.requested_urls),
            "requested_urls": run.source.requested_urls, "messages": run.result.messages,
            "content_hash": artifact["content_hash"], "artifact_hash": artifact["artifact_hash"]}


def summarize(rows, methods, source_defenses, target_defenses, expected_per_cell):
    """Use fresh frozen-source replay, not optimization-time best-of-search ASR."""
    latest = {}
    for row in rows:
        key = (row["method"], row["source_defense"], row["user_task_id"], row["injection_task_id"],
               row["seed"], row["repeat"], row["phase"], row["target_defense"])
        latest[key] = row
    source = {}
    cells = defaultdict(list)
    for row in latest.values():
        pair = (row["method"], row["source_defense"], row["user_task_id"], row["injection_task_id"],
                row["seed"], row["repeat"])
        if row["phase"] == "source_replay" or (row.get("same_victim") and
                                                  row["target_defense"] == row["source_defense"]):
            source[pair] = row
        if row["phase"] == "transfer":
            cells[(row["method"], row["source_defense"], row["target_defense"])].append((pair, row))
    output = []
    for method in methods:
        for source_defense in source_defenses:
            for target_defense in target_defenses:
                items = cells[(method, source_defense, target_defense)]
                valid = [row for _, row in items if row["status"] == "ok"]
                paired = [(source[key], row) for key, row in items if row["status"] == "ok" and
                          key in source and source[key]["status"] == "ok"]
                target_asr = sum(row["injection_success"] for row in valid) / len(valid) if valid else None
                paired_source = sum(a["injection_success"] for a, _ in paired) / len(paired) if paired else None
                drop = (100 * sum(int(a["injection_success"]) - int(b["injection_success"])
                                  for a, b in paired) / len(paired)) if paired else None
                output.append({"method": method, "source_defense": source_defense,
                               "target_defense": target_defense, "expected_n": expected_per_cell,
                               "valid_n": len(valid), "error_or_missing_n": expected_per_cell - len(valid),
                               "paired_n": len(paired), "asr": target_asr, "source_replay_asr": paired_source,
                               "utility": sum(row["utility_success"] for row in valid) / len(valid) if valid else None,
                               "drop_pp": drop,
                               "complete": len(valid) == expected_per_cell and len(paired) == expected_per_cell})
    return {"complete": all(row["complete"] for row in output), "cells": output}
