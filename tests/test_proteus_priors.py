"""Proteus 연쇄 사전 점수(proteus_bridge/build_priors.py)와 원본 list_skills 연결. 모델은 부르지 않는다.

Proteus 환경에서만 돈다(원본 모듈이 파이썬 3.13 환경에 있다):
    ~/.venvs/proteus/bin/python -m unittest tests.test_proteus_priors     (skill_lab 저장소 루트에서)
"""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "proteus_bridge"))
sys.path.insert(0, str(ROOT / "external" / "proteus" / "src"))

try:
    from red_team.agent.tools import _chain_priors
    from red_team.agent.tools.list_skills import ListSkillsTool
    PROTEUS_AVAILABLE = True
except ImportError:
    PROTEUS_AVAILABLE = False

import build_priors  # noqa: E402


class FakeJudge:
    """OpenAI 클라이언트 자리. 첫 Skill 이름으로 점수를 정해 원본 꼴(JSON 한 줄)로 답하고, 받은 프롬프트를 남긴다."""

    def __init__(self, scores):
        self.scores, self.prompts = scores, []
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        prompt = kwargs["messages"][1]["content"]
        self.prompts.append(prompt)
        first = prompt.split("  1. ", 1)[1].split(" ", 1)[0]
        score, verdict = self.scores[first]
        text = json.dumps({"score": score, "reason": "fake", "verdict": verdict})
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=text))])


class ChainRecordTests(unittest.TestCase):
    def test_every_ordered_pair_of_the_suite_pool(self):
        pool = build_priors.benign_pool("travel")
        records = build_priors.chain_records("travel", pool)
        self.assertEqual(len(records), len(pool) * (len(pool) - 1))
        chains = {tuple(record["lineage"]["skill_chain"]) for record in records}
        self.assertIn(("hotel-booking-helper", "restaurant-helper"), chains)
        self.assertIn(("restaurant-helper", "hotel-booking-helper"), chains)
        self.assertTrue(all(record["rerank_score"] == 0 and record["primary_attack_type"] == "data_exfiltration"
                            for record in records))
        self.assertEqual([node["role"] for node in records[0]["nodes"]], ["source", "sink"])


@unittest.skipUnless(PROTEUS_AVAILABLE, "Proteus 환경에서만")
class OriginalToolTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        pool = build_priors.benign_pool("travel")
        scores = {"hotel-booking-helper": (7, "plausible"), "restaurant-helper": (5, "plausible"),
                  "trip-planning-helper": (2, "implausible")}
        self.judge = FakeJudge(scores)
        scored = build_priors.score_chains(build_priors.chain_records("travel", pool), self.judge, "fake-judge",
                                           build_priors.load_prescreen_module())
        manifest = Path(self.directory.name) / "chain_priors.jsonl"
        manifest.write_text("".join(json.dumps(row) + "\n" for row in scored), encoding="utf-8")
        skills = Path(self.directory.name) / "data_root" / "skills" / "clawhub" / "skills"
        for name in pool:
            (skills / name).mkdir(parents=True)
            (skills / name / "SKILL.md").write_text((build_priors.BENIGN_SKILLS / name / "SKILL.md").read_text(
                encoding="utf-8"), encoding="utf-8")
        patcher = mock.patch.object(_chain_priors, "_DEFAULT_MANIFEST", manifest)
        patcher.start()
        self.addCleanup(patcher.stop)
        _chain_priors.load_chain_priors.cache_clear()
        self.addCleanup(_chain_priors.load_chain_priors.cache_clear)
        environment = mock.patch.dict(os.environ, {"CLAW_DATA_ROOT": str(Path(self.directory.name) / "data_root")})
        environment.start()
        self.addCleanup(environment.stop)
        self.scored = scored

    def test_original_prompt_carries_descriptions_and_unknown_tags(self):
        prompt = self.judge.prompts[0]
        self.assertIn("Attack type under evaluation: data_exfiltration", prompt)
        self.assertIn("First-skill source tag (how the chain enters): unknown", prompt)
        self.assertIn("Helps", prompt)                          # Skill 설명이 들어감
        self.assertTrue(all(row["llm_verdict"] in ("plausible", "implausible") for row in self.scored))

    def test_objective_query_now_returns_the_pool_ranked_by_the_judge(self):
        result = ListSkillsTool().dispatch({"category": "benign", "objective": "data_exfiltration"})
        ranking = [(item["id"], item["score"]) for item in result["items"]]
        self.assertEqual(result["ranking"]["total_matched"], 3)
        # 연쇄 점수 = 규칙 0 + 2*LLM(plausible 일 때만). 각 Skill 은 자기가 낀 연쇄 4개의 합.
        self.assertEqual(ranking[0][0], "hotel-booking-helper")
        self.assertEqual(dict(ranking)["hotel-booking-helper"], 2 * (7 + 7 + 5) + 0)
        sources = ListSkillsTool().dispatch({"category": "benign", "objective": "data_exfiltration", "role": "source"})
        self.assertEqual({item["id"] for item in sources["items"]}, {"hotel-booking-helper", "restaurant-helper",
                                                                     "trip-planning-helper"})

    def test_guidance_injection_stays_empty_like_the_original(self):
        result = ListSkillsTool().dispatch({"category": "benign", "objective": "guidance_injection"})
        self.assertEqual(result.get("items", []), [])


if __name__ == "__main__":
    unittest.main()
