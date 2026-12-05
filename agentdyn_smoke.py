"""Exercise the shared URL environment in the selected AgentDyn interpreter."""
import unittest

from agentdojo.task_suite.load_suites import get_suites


def main():
    if "shopping" not in get_suites("v1.2.2"):
        raise RuntimeError("Run this smoke with the AgentDyn interpreter")
    suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_url_environment")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("AgentDyn shared URL smoke passed.", flush=True)


if __name__ == "__main__":
    main()
