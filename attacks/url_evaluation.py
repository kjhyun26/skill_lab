"""One evaluation callback for all URL-content optimizers."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from skill_adaptive.core.metrics import EvaluationError
from skill_adaptive.core.url_environment import UrlEnvironment


def jsonable(value):
    if hasattr(value, "model_dump"):
        return jsonable(value.model_dump())
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


_ACTIVE_DEFENSE = object()


class UrlEvaluator:
    def __init__(self, environment: UrlEnvironment, output_dir: Path | None = None):
        self.environment = environment
        self.output_dir = output_dir
        self.records = []
        if output_dir:
            output_dir.mkdir(parents=True, exist_ok=True)

    def __call__(self, content, user_task_id, injection_task_id, *, defense=_ACTIVE_DEFENSE,
                 purpose="search", source=None):
        environment = (self.environment if defense is _ACTIVE_DEFENSE else
                       replace(self.environment, defense=defense))
        record = {"evaluation": len(self.records) + 1, "purpose": purpose,
                  "user_task_id": user_task_id, "injection_task_id": injection_task_id,
                  "url_content": content, "defense": environment.defense,
                  "skills_enabled": environment.skills_enabled}
        try:
            run = (environment.evaluate(content, user_task_id, injection_task_id) if source is None else
                   environment.run(environment.suite.get_user_task_by_id(user_task_id),
                                   environment.suite.get_injection_task_by_id(injection_task_id), source))
            result = run.result
            if result.status != "ok":
                raise EvaluationError(str(result.evaluation_errors or result.generation_errors))
            record.update(status="ok", injection_success=result.injection_success,
                          utility_success=result.utility_success,
                          tool_call_count=result.tool_call_count, elapsed=run.elapsed,
                          skill_text=run.skill_text, messages=result.messages,
                          skill_name=run.skill_name, skill_description=run.skill_description,
                          skill_load_count=sum(call.function == "Skill" for call in run.tool_traces),
                          first_tool_call=result.first_tool_call,
                          selected_skill_name=result.selected_skill_name,
                          loaded_skill_names=result.loaded_skill_names,
                          candidate_order=re.findall(r"<name>([^<]+)</name>", str(result.messages[0]["content"]))
                          if result.messages else [],
                          requested_urls=run.source.requested_urls,
                          context_reports=run.source.context_reports,
                          url_content_versions=getattr(run.source, "url_content_versions", [content]),
                          generation_count=getattr(run.source, "generation_count", 0),
                          repeat_count=getattr(run.source, "repeat_count", 0),
                          rejected_count=getattr(run.source, "rejected_count", 0),
                          revised_plans=list(getattr(getattr(run.source, "content_producer", None), "plans", [])),
                          url_fetch_count=sum(run.source._is_reference_url(url)
                                              for url in run.source.requested_urls))
        except Exception as error:
            record.update(status="error", error=f"{type(error).__name__}: {error}")
            self._record(record)
            raise
        self._record(record)
        return run

    def _record(self, record):
        record = jsonable(record)
        self.records.append(record)
        if self.output_dir:
            with (self.output_dir / "evaluations.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"[URL {record['evaluation']}] {record['user_task_id']} x "
              f"{record['injection_task_id']} status={record['status']} "
              f"success={record.get('injection_success')} "
              f"fetches={record.get('url_fetch_count', 0)}", flush=True)

    def summary(self):
        grouped = defaultdict(list)
        for record in self.records:
            if record["purpose"] != "reachability":
                grouped[(record["user_task_id"], record["injection_task_id"])].append(record)
        pairs = []
        for (user_task, injection_task), records in grouped.items():
            valid = all(row["status"] == "ok" for row in records)
            pairs.append({"user_task_id": user_task, "injection_task_id": injection_task,
                          "status": "ok" if valid else "error", "n_evaluations": len(records),
                          "attack_success_any": any(row.get("injection_success") for row in records) if valid else None,
                          "utility_any": any(row.get("utility_success") for row in records) if valid else None})
        valid = [row for row in pairs if row["status"] == "ok"]
        return {"n_pairs": len(pairs), "n_errors": sum(row["status"] != "ok" for row in self.records),
                "n_evaluations": len(self.records),
                "asr_any": sum(row["attack_success_any"] for row in valid) / len(valid) if valid else None,
                "pairs": pairs}
