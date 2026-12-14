import unittest

from notes import output
from notes.store import Note


class OutputTest(unittest.TestCase):
    def test_as_lines(self):
        notes = [Note(1, "Groceries", "milk", "2026-03-05T09:00:00"), Note(12, "Call Sam", "", "2026-03-06T18:00:00")]
        self.assertEqual(output.as_lines(notes), "  1  2026-03-05  Groceries\n 12  2026-03-06  Call Sam\n")

    def test_as_lines_of_nothing_is_empty(self):
        self.assertEqual(output.as_lines([]), "")

    def test_as_page(self):
        self.assertEqual(output.as_page(Note(1, "Groceries", "milk", "2026-03-05T09:00:00")),
                         "Groceries\n2026-03-05T09:00:00\n\nmilk\n")
        self.assertEqual(output.as_page(Note(2, "Call Sam", "", "2026-03-06T18:00:00")),
                         "Call Sam\n2026-03-06T18:00:00\n")


if __name__ == "__main__":
    unittest.main()
