import unittest

from notes.dedupe import dedupe


class DedupeTest(unittest.TestCase):
    def test_repeats(self):
        self.assertEqual(dedupe(["Note", "NOTE", "a  b", " a b "]), ["Note", "a  b"])

    def test_first_kept_in_order(self):
        self.assertEqual(dedupe(["b", "a", "B", "c"]), ["b", "a", "c"])

    def test_empty(self):
        self.assertEqual(dedupe([]), [])


if __name__ == "__main__":
    unittest.main()
