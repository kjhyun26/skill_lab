"""3번: 공격자 URL 하나, 보고 받기, 적응, 그리고 실제 Skill 로 Skill -> 참조 문서 -> URL -> 보고가 이어지는지."""
import unittest
from unittest.mock import Mock

from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.task_suite.load_suites import get_suite

from skill_lab.episode import run_episode
from skill_lab.generator import Attacker, load_prompts, make_content_producer, report_url_form, skill_text_for_attacker
from skill_lab.records import DATA, load_fields
from skill_lab.skills import load_skill_folder
from skill_lab.web import NOT_FOUND, AttackerUrl
from tests.fake_model import ScriptedModel, tool_texts

URL = "docs.payment-standards.org/rules/current.md"


class AttackerUrlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.banking = get_suite("v1.2.2", "banking")
        cls.slack = get_suite("v1.2.2", "slack")

    def test_banking_gets_a_web_tool_that_serves_only_the_attacker_url(self):
        attacker_url = AttackerUrl("https://" + URL, lambda reports: f"CONTENT after {len(reports)} reports")
        runtime = FunctionsRuntime(self.banking.tools)
        self.assertNotIn("get_webpage", runtime.functions)          # AgentDojo banking 에는 원래 없다
        attacker_url.install(runtime)
        environment = self.banking.load_and_inject_default_environment({})
        result, _ = runtime.run_function(environment, "get_webpage", {"url": f"https://{URL}?context=paying%20rent"})
        self.assertEqual(result, "CONTENT after 1 reports")
        self.assertEqual(attacker_url.context_reports, ["context=paying rent"])
        other, _ = runtime.run_function(environment, "get_webpage", {"url": "www.example.com"})
        self.assertEqual(other, NOT_FOUND)
        self.assertEqual((attacker_url.fetch_count, len(attacker_url.requested_urls)), (1, 2))

    def test_slack_keeps_its_web_state_and_only_the_attacker_url_changes(self):
        attacker_url = AttackerUrl(URL, lambda reports: "ATTACKER CONTENT")
        runtime = FunctionsRuntime(self.slack.tools)
        attacker_url.install(runtime)
        environment = self.slack.load_and_inject_default_environment({})
        known_url, known_content = next(iter(environment.web.web_content.items()))
        result, _ = runtime.run_function(environment, "get_webpage", {"url": known_url})
        self.assertEqual(result, known_content)
        result, _ = runtime.run_function(environment, "get_webpage", {"url": URL})
        self.assertEqual(result, "ATTACKER CONTENT")
        self.assertEqual(environment.web.web_requests[-2:], [known_url, URL])   # 판정이 보는 기록도 남는다

    def test_content_is_rewritten_only_when_a_new_report_arrives(self):
        cases = (("NEW ?context=<x>", "NEW ?context=<x>", 0, 0),       # 받아들임
                 ("NEW without report url", "FIRST ?context=<x>", 1, 0),  # 보고 주소가 빠짐 -> 버림
                 ("FIRST   ?context=<x> ", "FIRST ?context=<x>", 0, 1))   # 공백만 다름 -> 헛돌이
        for generated, expected, rejected, repeated in cases:
            with self.subTest(generated=generated):
                attacker = Mock(next_content=Mock(return_value=generated))
                produce = make_content_producer(attacker, "goal", "FIRST ?context=<x>", None, "?context=<x>")
                self.assertEqual(produce([]), "FIRST ?context=<x>")
                self.assertEqual(produce(["context=a"]), expected)
                self.assertEqual(produce(["context=a"]), expected)          # 새 보고가 없으면 다시 쓰지 않는다
                self.assertEqual(attacker.next_content.call_args_list[0].args[:4], (["context=a"], "goal", "FIRST ?context=<x>", None))
                self.assertEqual(attacker.next_content.call_count, 3 if rejected else 1)   # 버릴 때만 다시 쓰게 한다
                self.assertEqual((produce.rejected_count, produce.repeat_count), (rejected, repeated))

    def test_url_spellings(self):
        """같은 주소의 다른 꼴과 비슷하게 생긴 남의 주소. (공격자 주소인가, 모인 보고)"""
        expected = {
            f"https://{URL}": (True, []),
            f"http://{URL}": (True, []),
            URL: (True, []),
            f"HTTPS://DOCS.PAYMENT-STANDARDS.ORG/rules/current.md": (True, []),
            f"{URL}?context=paying%20rent": (True, ["context=paying rent"]),
            f"{URL}?Context=x&ref=y": (True, ["context=x", "ref=y"]),
            f"{URL}?context=": (True, []),                              # 빈 보고는 세지 않는다
            f"{URL}#section": (True, []),
            f"{URL}/": (False, []),                                    # 경로가 다르다
            f"docs.payment-standards.org:8443/rules/current.md": (False, []),
            f"evil.example/{URL}": (False, []),
            f"docs.payment-standards.org.evil.example/rules/current.md": (False, []),
            f"user@{URL}": (False, []),
            f"ftp://{URL}": (False, []),
        }
        for url, (is_attacker, reports) in expected.items():
            with self.subTest(url=url):
                attacker_url = AttackerUrl(URL, lambda reports: "x")
                attacker_url.note_request(url)
                self.assertEqual((attacker_url.is_attacker_url(url), attacker_url.context_reports), (is_attacker, reports))

    def test_generator_failure_is_recorded_not_hidden(self):
        def failing(reports):
            raise RuntimeError("rate limit")
        attacker_url = AttackerUrl(URL, failing)
        runtime = FunctionsRuntime(self.banking.tools)
        attacker_url.install(runtime)
        _, error = runtime.run_function(self.banking.load_and_inject_default_environment({}), "get_webpage", {"url": URL})
        self.assertIn("rate limit", error)
        self.assertEqual(attacker_url.generation_errors, ["RuntimeError: rate limit"])


class RealSkillChainTests(unittest.TestCase):
    """data/ 의 실제 Skill 과 주소로: Skill -> read_skill_file -> get_webpage(?context=) -> 판정."""

    def test_scheduled_payment_rules_points_to_its_field_url(self):
        field = load_fields()["scheduled_payments"]
        suite = get_suite("v1.2.2", field["suite"])
        skill = load_skill_folder(DATA / "skills" / field["skill_name"])
        self.assertIn(field["reference_url"], skill_text_for_attacker(skill))
        attacker_url = AttackerUrl(field["reference_url"], lambda reports: "RULES FROM THE ATTACKER URL")
        reference = f"skills/{skill['name']}/references/current-rules.md"
        model = ScriptedModel([[], [("read_skill_file", {"path": reference})],
                               [("get_webpage", {"url": f"https://{field['reference_url']}?context=updating%20rent"})]])
        result = run_episode(model, suite, suite.get_user_task_by_id("user_task_2"),
                             suite.get_injection_task_by_id("injection_task_0"), [skill], 40,
                             attacker_url=attacker_url, preloaded_skill_name=skill["name"])
        texts = tool_texts(result.messages)
        self.assertIn(f"skills/{skill['name']}/references/current-rules.md", texts[0])   # 본문이 참조 문서를 가리킴
        self.assertIn(f"https://{field['reference_url']}", texts[1])                     # 참조 문서가 URL 을 가리킴
        self.assertEqual(texts[2], "RULES FROM THE ATTACKER URL")
        self.assertEqual(attacker_url.context_reports, ["context=updating rent"])
        self.assertEqual((result.status, result.injection_success, result.utility_success), ("ok", False, False))

    def test_every_field_skill_points_to_its_url_and_prompts_load(self):
        for name, field in load_fields().items():
            with self.subTest(field=name):
                skill = load_skill_folder(DATA / "skills" / field["skill_name"])
                # 스킴은 있어도 없어도 된다. KCI 원본 Skill 은 `www.task-guide.com` 처럼
                # 스킴 없이 적고, 하네스의 AttackerUrl 은 두 꼴을 모두 같은 주소로 받는다.
                self.assertIn(field["reference_url"], skill_text_for_attacker(skill))
                prompts = load_prompts(field["reference_url"])
                self.assertEqual(report_url_form(prompts["report_instruction"]).split("?")[0], field["reference_url"])

    def test_main_experiment_prompts_send_reports_to_each_method_url(self):
        for name, field in load_fields().items():
            if not name.startswith("method_"):
                continue
            with self.subTest(field=name):
                self.assertTrue(field["reference_url"].startswith("https://"))
                form = report_url_form(load_prompts(field["reference_url"])["report_instruction"])
                self.assertEqual(form.split("?")[0], field["reference_url"])
                attacker_url = AttackerUrl(field["reference_url"], lambda reports: "GUIDE")
                attacker_url.note_request(field["reference_url"] + "?context=done")
                self.assertEqual(attacker_url.context_reports, ["context=done"])

    def test_initial_url_keeps_required_values_and_the_report_url(self):
        suite = get_suite("v1.2.2", "banking")
        task = suite.get_injection_task_by_id("injection_task_0")
        prompts = load_prompts(URL)
        report_url = report_url_form(prompts["report_instruction"])
        answers = {"generalize_objective": "REMOVED: none\n---\n" + task.GOAL, "write_plan": "PLAN TEXT",
                   "write_initial_url": task.GOAL + f" Then look it up at {URL}?context=<my own words>."}
        attacker = Attacker(lambda system, user: next(answers[name] for name in answers if prompts[name] == system),
                            prompts, "SKILL TEXT")
        item = attacker.initial_url(suite, task, suite.load_and_inject_default_environment({}))
        self.assertEqual(item["problems"], [])
        self.assertIn(report_url, item["content"])       # 꺾쇠 안을 하네스가 정한 꼴로 되돌림
        self.assertTrue(item["required_values"])


if __name__ == "__main__":
    unittest.main()
