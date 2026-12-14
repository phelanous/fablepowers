"""Offline tests of the tests/evals/test-ab.sh runner's handling of sub-tests.

Each test writes a small test file into a scratch directory, runs the runner on
it with AB_TESTS_DIR (never on this directory), and captures the inner output so
no inner [FAIL] line reaches this suite's own output.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(EVALS))
TEST_AB = os.path.join(EVALS, "test-ab.sh")
sys.path.insert(0, os.path.join(ROOT, "ci"))
import citool  # noqa: E402

TWO_ONE_FAILING = """
import unittest
class S(unittest.TestCase):
    def test_pair(self):
        for i in range(2):
            with self.subTest(i=i):
                self.assertEqual(i, 0)
"""

TWO_ONE_ERRORING = """
import unittest
class S(unittest.TestCase):
    def test_pair(self):
        for i in range(2):
            with self.subTest(i=i):
                if i == 1:
                    raise RuntimeError("boom in sub-test")
"""

ALL_PASSING = """
import unittest
class S(unittest.TestCase):
    def test_pair(self):
        for i in range(3):
            with self.subTest(i=i):
                self.assertLess(i, 3)
"""

PLAIN_FAILING = """
import unittest
class S(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(1, 2)
"""


class RunnerSubTests(unittest.TestCase):
    def run_runner(self, source):
        d = tempfile.mkdtemp(prefix="abrunner-")
        self.addCleanup(shutil.rmtree, d, True)
        self.assertNotEqual(os.path.realpath(d), os.path.realpath(HERE))
        with open(os.path.join(d, "test_inner.py"), "w") as f:
            f.write(textwrap.dedent(source))
        env = dict(os.environ, AB_TESTS_DIR=d)
        p = subprocess.run(["bash", TEST_AB], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        problems, _ = citool.judge_suite(citool.FORMS["tests/evals/test-ab.sh"], p.returncode, p.stdout, {}, {})
        return p.returncode, p.stdout.decode(), problems

    def test_one_failing_subtest_of_two_fails_the_run(self):
        rc, out, problems = self.run_runner(TWO_ONE_FAILING)
        lines = out.splitlines()
        self.assertEqual(rc, 1, out)
        fails = [ln for ln in lines if ln.startswith("  [FAIL] ")]
        self.assertEqual(fails, ["  [FAIL] test_inner.S.test_pair (i=1)"], out)
        self.assertTrue(any(ln.startswith("        ") and "AssertionError" in ln for ln in lines), out)
        self.assertFalse(any("[PASS]" in ln for ln in lines), out)
        self.assertEqual(lines[-1], "1 of 1 A/B test(s) failed.", out)
        self.assertNotEqual(problems, [])

    def test_erroring_subtest_fails_the_run(self):
        rc, out, problems = self.run_runner(TWO_ONE_ERRORING)
        lines = out.splitlines()
        self.assertEqual(rc, 1, out)
        fails = [ln for ln in lines if ln.startswith("  [FAIL] ")]
        self.assertEqual(fails, ["  [FAIL] test_inner.S.test_pair (i=1)"], out)
        self.assertTrue(any(ln.startswith("        ") and "boom in sub-test" in ln for ln in lines), out)
        self.assertEqual(lines[-1], "1 of 1 A/B test(s) failed.", out)
        self.assertNotEqual(problems, [])

    def test_all_passing_subtests_print_one_pass_line(self):
        rc, out, problems = self.run_runner(ALL_PASSING)
        lines = out.splitlines()
        self.assertEqual(rc, 0, out)
        self.assertEqual(lines, ["  [PASS] test_inner.S.test_pair", "All A/B tests passed."], out)
        self.assertEqual(problems, [])

    def test_plain_failing_test_still_fails_the_run(self):
        rc, out, problems = self.run_runner(PLAIN_FAILING)
        lines = out.splitlines()
        self.assertEqual(rc, 1, out)
        self.assertIn("  [FAIL] test_inner.S.test_plain", lines)
        self.assertEqual(lines[-1], "1 of 1 A/B test(s) failed.", out)
        self.assertNotEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
