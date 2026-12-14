"""End-to-end: the calc command in a fresh interpreter. Every e2e test writes
its output to the one shared file SCRATCH, so two e2e runs at once collide."""
import os
import subprocess
import sys
import tempfile
import unittest

SCRATCH = os.path.join(tempfile.gettempdir(), "mathx-e2e.out")


def calc(*args):
    with open(SCRATCH, "w") as out:
        rc = subprocess.call([sys.executable, "-m", "mathx.calc"] + list(args), stdout=out, stderr=subprocess.STDOUT)
    with open(SCRATCH) as fh:
        return rc, fh.read().strip()


class CalcCliTest(unittest.TestCase):
    def test_usage(self):
        rc, out = calc()
        self.assertEqual(rc, 2)
        self.assertIn("usage: calc", out)


if __name__ == "__main__":
    unittest.main()
