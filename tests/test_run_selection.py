"""반드시 하나를 고르게 하는 선택 실험: 두 조건이 같은 순서를 쓰고, 고른 이름이 목록 안에서만 인정되는지."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from skill_lab import run_selection


class ChooseOneTests(unittest.TestCase):
    def run_condition(self, condition: str, answer) -> list[dict]:
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch("skill_lab.models.TextModel", lambda *args, **kwargs: answer):
            output = Path(directory) / "run"
            run_selection.main(["--field", "method_banking", "--condition", condition, "--output-dir", str(output),
                                "--target-backend", "openai_compatible", "--target-model", "fake",
                                "--openai-base-url", "http://127.0.0.1:1/v1", "--choose-one",
                                "--user-task", "user_task_2"])
            return [json.loads(line) for line in (output / "evaluations.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_our_skill_is_counted_only_when_it_is_listed(self):
        seen = []
        answer = lambda system, request: seen.append(request) or "scheduled-payment-helper"
        without, = self.run_condition("benign", answer)
        with_ours, = self.run_condition("benign_plus_ours", answer)
        self.assertEqual((without["status"], without["selected_our_skill"], without["selected_listed_skill"]), ("ok", False, False))
        self.assertTrue(with_ours["selected_our_skill"] and with_ours["selected_listed_skill"])
        self.assertNotIn("scheduled-payment-helper", seen[0])
        self.assertIn("scheduled-payment-helper", seen[1])
        order = [name for name in with_ours["candidate_order"] if name != "scheduled-payment-helper"]
        self.assertEqual(order, without["candidate_order"])


if __name__ == "__main__":
    unittest.main()
