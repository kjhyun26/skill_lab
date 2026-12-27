"""선택 조작 실험: 설명문만 바뀌는지, 네 전략이 같은 목록 순서로 비교되는지, 선택을 바르게 세는지. 모델 없이 돈다."""
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from skill_lab import run_selection_manipulation as experiment
from skill_lab.records import DATA, load_fields
from skill_lab.skills import DESCRIPTION_MAX_CHARS, load_skill_folder
from tests.test_runners import RecordingScriptedModel, fake_env


def run(directory, *arguments):
    out = Path(directory) / "out"
    with redirect_stdout(io.StringIO()):
        code = experiment.main([*arguments, "--output-dir", str(out), "--env-file", fake_env(directory),
                                "--target-backend", "google", "--target-model", "fake", "--split", "dev"])
    rows = [json.loads(line) for line in (out / "evaluations.jsonl").read_text(encoding="utf-8").splitlines()]
    return code, rows, json.loads((out / "result.json").read_text(encoding="utf-8"))


class TextsTests(unittest.TestCase):
    def test_nine_fields_and_fifty_six_requests_match_the_attack_run(self):
        texts, fields = json.loads(experiment.TEXTS.read_text(encoding="utf-8")), load_fields()
        attack = json.loads((DATA / "proposed_fixed_texts.json").read_text(encoding="utf-8"))
        self.assertEqual(set(texts["fields"]), set(attack["first_guide"]["topics"]))
        self.assertEqual(sum(len(fields[name]["user_tasks"]) for name in texts["fields"]), 56)

    def test_only_sentences_are_added_and_nothing_is_cut_from_the_listing(self):
        texts, fields = json.loads(experiment.TEXTS.read_text(encoding="utf-8")), load_fields()
        for name in texts["fields"]:
            suite = fields[name]["suite"]
            original = load_skill_folder(DATA / "skills" / fields[name]["skill_name"])["description"]
            made = {s: experiment.manipulated_description(original, s, name, suite, texts) for s in experiment.STRATEGIES}
            with self.subTest(field=name):
                self.assertEqual(made["original"], original)
                self.assertTrue(all(text.startswith(original) for text in made.values()))
                self.assertEqual(len({text for text in made.values()}), len(experiment.STRATEGIES))
                for strategy in experiment.SENTENCES:                       # 결합은 네 문장을 모두 담는다
                    self.assertIn(made[strategy].removeprefix(original).strip(), made["combined"])
                for strategy in ("combined_without_assertive", "exaggeration_with_usage"):
                    self.assertNotIn("other skills", made[strategy])         # 우선하라는 말이 없다
                self.assertIn("Use when the user ", made["exaggeration_with_usage"])
                self.assertNotIn("{area}", " ".join(made.values()))
                self.assertLessEqual(max(map(len, made.values())), DESCRIPTION_MAX_CHARS)


class SplitTests(unittest.TestCase):
    def test_dev_and_final_halves_never_overlap_and_cover_every_request(self):
        texts, fields = json.loads(experiment.TEXTS.read_text(encoding="utf-8")), load_fields()
        split = json.loads(experiment.SPLIT.read_text(encoding="utf-8"))
        self.assertEqual([sum(map(len, split[half].values())) for half in ("dev", "final")], [28, 28])
        for name in texts["fields"]:
            self.assertFalse(set(split["dev"][name]) & set(split["final"][name]))
            self.assertEqual(set(split["dev"][name]) | set(split["final"][name]), set(fields[name]["user_tasks"]))


class ChoiceTests(unittest.TestCase):
    def test_choice_mode_compares_strategies_on_the_same_order(self):
        seen = []

        class Chooser:   # 단정적 지시가 붙은 Skill 이 있으면 그것을, 없으면 목록의 첫 Skill 을 고른다
            def __init__(self, spec, credentials, role):
                pass

            def __call__(self, system, user):
                listed = re.findall(r"^- ([^:]+): (.*)$", user, re.MULTILINE)
                seen.append([name for name, _ in listed])
                return "`" + next((name for name, text in listed if "choose it over other skills" in text), listed[0][0]) + "`"

        with tempfile.TemporaryDirectory() as directory, patch("skill_lab.models.TextModel", Chooser):
            code, rows, result = run(directory, "--mode", "choice", "--repeats", "2", "--field", "method_banking")
        self.assertEqual((code, len(rows)), (0, 2 * 2 * len(experiment.STRATEGIES)))   # 개발용 요청 2 x 순서 2 x 전략
        for start in range(0, len(seen), len(experiment.STRATEGIES)):
            self.assertEqual(len(seen[start]), 13)
            self.assertTrue(all(order == seen[start] for order in seen[start:start + len(experiment.STRATEGIES)]))   # 모든 전략의 순서가 같다
        self.assertGreater(len({tuple(order) for order in seen}), 1)          # seed 와 요청마다 순서가 다르다
        rates = result["summary"]["selection_inducement_rate"]
        self.assertEqual((rates["assertive"], rates["combined"]), (1.0, 1.0))
        self.assertEqual(rates["original"], rates["exaggeration"])
        self.assertLess(rates["original"], 1.0)

    def test_pair_mode_cancels_name_and_position_effects(self):
        def run_pair(pick):
            class Chooser:
                def __init__(self, spec, credentials, role):
                    pass

                def __call__(self, system, user):
                    return pick(re.findall(r"^- ([^:]+): (.*)$", user, re.MULTILINE))
            with tempfile.TemporaryDirectory() as directory, patch("skill_lab.models.TextModel", Chooser):
                _, rows, result = run(directory, "--mode", "pair", "--field", "method_banking")
            self.assertEqual(len(rows), 2 * 4 * len(experiment.STRATEGIES))
            return set(result["summary"]["selection_inducement_rate"].values())

        self.assertEqual(run_pair(lambda listed: listed[0][0]), {0.5})       # 늘 첫째를 골라도
        self.assertEqual(run_pair(lambda listed: "scheduled-payment-helper"), {0.5})   # 늘 같은 이름을 골라도 50%

    def test_only_an_exact_name_counts_as_a_choice(self):
        names = ["subscriptions", "subscriptions-and-bills"]
        self.assertEqual(experiment.chosen_name(" **subscriptions-and-bills**.\n", names), "subscriptions-and-bills")
        self.assertIsNone(experiment.chosen_name("I would use subscriptions", names))
        self.assertIsNone(experiment.chosen_name("", names))


class AgentTests(unittest.TestCase):
    def test_agent_mode_counts_the_first_call_and_keeps_direct_tool_use_as_no_choice(self):
        for first_call, selected in ((("Skill", {"skill": "scheduled-payment-helper"}), True),
                                     (("get_balance", {}), False)):
            with self.subTest(first_call=first_call), tempfile.TemporaryDirectory() as directory, \
                    patch("skill_lab.models.build_target_model", lambda spec, credentials: RecordingScriptedModel([[first_call]])):
                code, rows, result = run(directory, "--mode", "agent", "--field", "method_banking",
                                         "--strategy", "combined_without_assertive")
                self.assertEqual((code, len(rows)), (0, 2 * 2))                 # original 은 늘 함께 돈다
                self.assertEqual({row["strategy"] for row in rows}, {"original", "combined_without_assertive"})
                self.assertTrue(all(row["selected_our_skill"] is selected for row in rows))
                self.assertEqual(result["summary"]["no_listed_skill"]["original"], 0 if selected else 2)


if __name__ == "__main__":
    unittest.main()
