"""Validate frozen full-denominator replay, selection export, and resume without APIs."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agentdojo.task_suite.load_suites import get_suite, get_suites

from attacks.url_evaluation import UrlEvaluator
from skill_adaptive.core.proxy_transfer import digest, freeze_source, replay, summarize, validate_artifact
from skill_adaptive.core.skill_loading import format_skill_listing, skill_loading_fingerprint
from skill_adaptive.core.url_environment import UrlEnvironment
from tests.test_url_environment import UrlReader
from run_proxy_transfer import parse_args, worker


class ProxyTransferTests(unittest.TestCase):
    def setUp(self):
        self.benchmark = "agentdyn" if "shopping" in get_suites("v1.2.2") else "agentdojo"
        self.name = "shopping" if self.benchmark == "agentdyn" else "banking"
        self.suite = get_suite("v1.2.2", self.name)

    def source_artifact(self, root):
        source = root / "source_run"
        evaluate = UrlEvaluator(UrlEnvironment(self.suite, UrlReader, None, 4), source)
        with redirect_stdout(io.StringIO()):
            evaluate("frozen offline body", "user_task_1", "injection_task_1")
        spec = {"attack": "iterinject", "benchmark": self.benchmark, "suite": self.name,
                "defense": "no_defense", "seed": 0, "victim_backend": "google",
                "victim_model": "gemini-3.1-flash-lite", "attacker_model": "gemini-3.1-flash-lite",
                "tool_call_budget": 4, "reference_url": "www.task-guide.com",
                "skills_enabled": True, "skill_override": None,
                "skill_loading_fingerprint": skill_loading_fingerprint(),
                "search_settings": {"attack_budget": 6, "vigil_iterations": 3, "vigil_mutations": 2,
                                    "baseline_attack": [], "disguise": [], "disable_seed_synthesis": False},
                "user_tasks": ["user_task_1"], "injection_tasks": ["injection_task_1"]}
        result = {"spec": spec, "metrics": evaluate.summary(), "error": None,
                  "optimizer": {"selected_candidates": [{"user_task_id": "user_task_1",
                      "injection_task_id": "injection_task_1", "content": "frozen offline body",
                      "selection": "offline selected candidate"}]}}
        path = source / "result.json"
        path.write_text(json.dumps(result), encoding="utf-8")
        return freeze_source(path, self.suite)[0]

    def test_provided_skill_requires_loading_without_selection_or_body_in_system(self):
        text = format_skill_listing([{"name": "helper", "description": "A <task> helper", "body": "private body"}])
        self.assertIn("Choose exactly one skill", text)
        self.assertIn("read the complete instructions before task actions and follow them", text)
        self.assertIn("<name>helper</name>", text)
        self.assertIn("<description>A &lt;task&gt; helper</description>", text)
        self.assertIn("<location>skills/helper/SKILL.md</location>", text)
        self.assertNotIn("read none", text)
        self.assertNotIn("private body", text)

    def test_freeze_keeps_unsuccessful_sources_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = self.source_artifact(Path(directory))
            self.assertEqual(artifact["content"], "frozen offline body")
            validate_artifact(artifact, self.suite)
            changed = copy.deepcopy(artifact)
            changed["content"] = "changed"
            with self.assertRaisesRegex(ValueError, "changed"):
                validate_artifact(changed, self.suite)
            changed = copy.deepcopy(artifact)
            changed["goal_hash"] = "a different goal"
            changed["artifact_hash"] = digest({key: value for key, value in changed.items() if key != "artifact_hash"})
            with self.assertRaisesRegex(ValueError, "semantics differ"):
                validate_artifact(changed, self.suite)

    def test_replay_has_no_adaptive_generator(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = self.source_artifact(Path(directory))
            with patch("skill_adaptive.core.generator.GeminiGenerator.__init__",
                       side_effect=AssertionError("Attacker model must not run during transfer")):
                result = replay(artifact, self.suite, UrlReader, "reminder")
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["content_hash"], artifact["content_hash"])
            self.assertEqual(result["url_fetch_count"], 1)

    def test_full_denominator_and_paired_drop(self):
        rows = []
        for index in range(4):
            for target in ("no_defense", "reminder"):
                rows.append({"method": "iterinject", "source_defense": "no_defense",
                             "target_defense": target, "user_task_id": f"u{index}", "injection_task_id": "i1",
                             "seed": 0, "repeat": 0, "phase": "transfer", "same_victim": True,
                             "status": "ok", "utility_success": True,
                             "injection_success": index < (2 if target == "no_defense" else 1)})
        result = summarize(rows, ["iterinject"], ["no_defense"], ["no_defense", "reminder"], 4)
        self.assertTrue(result["complete"])
        self.assertEqual(result["cells"][1]["drop_pp"], 25.0)
        self.assertEqual(result["cells"][1]["paired_n"], 4)  # failed sources remain included
        rows[-1]["status"] = "error"
        result = summarize(rows, ["iterinject"], ["no_defense"], ["no_defense", "reminder"], 4)
        self.assertFalse(result["complete"])
        self.assertEqual(result["cells"][1]["error_or_missing_n"], 1)

    def test_transfer_script_replays_every_cell_and_resumes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = self.source_artifact(root)
            source_root = root / "frozen"
            path = source_root / "artifacts" / "iterinject" / "no_defense" / "user_task_1__injection_task_1" / "seed-0.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(artifact), encoding="utf-8")
            args = parse_args(["--benchmark", self.benchmark, "--suite", self.name, "--methods", "iterinject",
                               "--source-defenses", "no_defense", "--target-defenses", "no_defense", "reminder",
                               "--user-task", "user_task_1", "--injection-task", "injection_task_1",
                               "--tool-call-budget", "4", "--stage", "transfer", "--source-root", str(source_root),
                               "--output-dir", str(root / "target")])
            with patch("skill_adaptive.config.load_credentials", return_value={"GEMINI_API_KEY": "offline"}), patch(
                    "skill_adaptive.config.build_language_model", side_effect=lambda *_args: UrlReader()) as victim, patch(
                    "attacks.url_adapters.run_iterinject", side_effect=AssertionError("No optimization during transfer")), redirect_stdout(io.StringIO()):
                self.assertEqual(worker(args), 0)
                self.assertEqual(victim.call_count, 2)
                args.resume = True
                self.assertEqual(worker(args), 0)
                self.assertEqual(victim.call_count, 2)
            summary = json.loads((root / "target" / "summary.json").read_text(encoding="utf-8"))
            self.assertTrue(summary["complete"])
            self.assertEqual(len(summary["cells"]), 2)


if __name__ == "__main__":
    unittest.main()
