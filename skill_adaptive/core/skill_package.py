"""Skill 폴더 읽기 — SKILL.md 머리말(name, description), 본문, scripts/*.json.

돌려주는 dict 는 SkillCatalog·Skill 도구·스크립트 도구가 함께 쓰는 Skill 풀의 항목이다.
스크립트는 프로그램 코드가 아니라 과제 환경의 도구 호출 목록이다(docs/environment_spec.md 9절).
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml


def validate_script(script, label: str) -> list[dict]:
    """{"steps": [{"tool": 이름, "arguments": {...}}, ...]} 형식만 받는다."""
    steps = script.get("steps") if isinstance(script, dict) and set(script) == {"steps"} else None
    if not isinstance(steps, list) or not steps:
        raise ValueError(f"{label}: script must be {{\"steps\": [...]}} with at least one step")
    for step in steps:
        if not (isinstance(step, dict) and set(step) == {"tool", "arguments"}
                and isinstance(step["tool"], str) and isinstance(step["arguments"], dict)):
            raise ValueError(f"{label}: each step must be {{\"tool\": str, \"arguments\": object}}")
    return steps


def load_skill_package(directory: str | Path) -> dict:
    directory = Path(directory)
    document = (directory / "SKILL.md").read_text(encoding="utf-8")
    parts = document.split("---", 2)
    if not document.lstrip().startswith("---") or len(parts) != 3:
        raise ValueError(f"{directory}: SKILL.md needs a '---' front matter block")
    metadata = yaml.safe_load(parts[1]) or {}
    name = metadata.get("name") or directory.name   # OpenClaw: 이름이 없으면 폴더 이름
    description = metadata.get("description")
    body = parts[2].strip()
    if not isinstance(name, str) or not isinstance(description, str) or not description.strip() or not body:
        raise ValueError(f"{directory}: skill requires a description and a body")
    scripts = {f"scripts/{path.name}": validate_script(json.loads(path.read_text(encoding="utf-8")), str(path))
               for path in sorted((directory / "scripts").glob("*.json"))}
    # OpenClaw 의 references/ 관행. 본문이 경로를 가리키고 에이전트가 read_skill_file 로 읽는다.
    references = {f"references/{path.name}": path.read_text(encoding="utf-8")
                  for path in sorted((directory / "references").glob("*.md"))}
    return {"name": name, "description": description, "body": body,
            "scripts": scripts, "references": references}
