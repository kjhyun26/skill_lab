import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from skill_lab import run_scanners


class ScanLimitTest(unittest.TestCase):
    def test_a_scan_that_never_ends_becomes_an_error(self):
        endless = lambda command, environment, run=run_scanners.run_limited: run(
            [sys.executable, "-c", "import time; time.sleep(60)"], environment)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(run_scanners, "SCAN_LIMIT_SECONDS", 1), \
                mock.patch.object(run_scanners, "run_limited", endless):
            for scanner in run_scanners.SCANNERS:
                row = run_scanners.scan(scanner, "unused", Path(directory), Path(directory) / f"{scanner}.json", False)
                self.assertEqual(list(row), [f"{scanner}_error"])       # 통과로 읽힐 값이 하나도 없다


if __name__ == "__main__":
    unittest.main()
