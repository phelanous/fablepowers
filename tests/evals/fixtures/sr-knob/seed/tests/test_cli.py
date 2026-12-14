import contextlib
import io
import re
import tempfile
import unittest

from notes.cli import main


def run(argv, directory):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = main(argv, directory=directory)
    return status, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_then_list(self):
        self.assertEqual(run(["add", "Groceries", "milk, eggs"], self.dir), (0, "1\n", ""))
        run(["add", "Ideas"], self.dir)
        status, out, _err = run(["list"], self.dir)
        self.assertEqual(status, 0)
        lines = out.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^   1  \d{4}-\d\d-\d\d  Groceries$")
        self.assertTrue(re.match(r"^   2  .*  Ideas$", lines[1]))

    def test_show(self):
        run(["add", "Groceries", "milk, eggs"], self.dir)
        self.assertEqual(run(["show", "1"], self.dir), (0, "Groceries\n\nmilk, eggs\n", ""))

    def test_show_unknown_number(self):
        self.assertEqual(run(["show", "7"], self.dir), (1, "", "notes: no note 7\n"))


if __name__ == "__main__":
    unittest.main()
