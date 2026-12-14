import contextlib
import datetime
import io
import tempfile
import unittest

from notes import store
from notes.cli import main


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *argv):
        out = io.StringIO()
        status = main(list(argv), directory=self.dir, out=out)
        return status, out.getvalue()

    def test_add_prints_the_id(self):
        self.assertEqual(self.run_cli("add", "Groceries", "milk"), (0, "added 1\n"))
        self.assertEqual(store.get(self.dir, 1).body, "milk")

    def test_add_refuses_a_title_over_the_limit(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            status, _ = self.run_cli("add", "x" * 201)
        self.assertEqual(status, 2)
        self.assertIn("longer than 200", err.getvalue())
        self.assertEqual(store.load(self.dir), [])

    def test_add_refuses_a_body_over_the_limit(self):
        with contextlib.redirect_stderr(io.StringIO()):
            status, _ = self.run_cli("add", "Title", "x" * 10001)
        self.assertEqual(status, 2)

    def test_list(self):
        store.add(self.dir, "Groceries", now=datetime.datetime(2026, 3, 5, 9, 0))
        store.add(self.dir, "Call Sam", now=datetime.datetime(2026, 3, 6, 18, 0))
        self.assertEqual(self.run_cli("list"),
                         (0, "  1  2026-03-05  Groceries\n  2  2026-03-06  Call Sam\n"))

    def test_list_with_no_notes_prints_nothing(self):
        self.assertEqual(self.run_cli("list"), (0, ""))

    def test_show(self):
        store.add(self.dir, "Groceries", "milk, eggs", now=datetime.datetime(2026, 3, 5, 9, 0))
        self.assertEqual(self.run_cli("show", "1"), (0, "Groceries\n2026-03-05T09:00:00\n\nmilk, eggs\n"))

    def test_show_unknown_id(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            status, out = self.run_cli("show", "7")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("no note 7", err.getvalue())


if __name__ == "__main__":
    unittest.main()
