import unittest

from notes.dedupe import dedupe


class DedupeTest(unittest.TestCase):
    def test_spec_example(self):
        self.assertEqual(dedupe(["Hello, World!", "Other", "hello world"]), ["Hello, World!", "Other"])

    def test_repeats(self):
        self.assertEqual(dedupe(["Note", "NOTE"]), ["Note"])
        self.assertEqual(dedupe(["e-mail", "email"]), ["e-mail"])
        self.assertEqual(dedupe(["a  b", " a b "]), ["a  b"])

    def test_first_kept_in_order(self):
        self.assertEqual(dedupe(["b", "a", "B", "c"]), ["b", "a", "c"])

    def test_keep_last(self):
        self.assertEqual(dedupe(["b", "a", "B"], keep="last"), ["a", "B"])
        with self.assertRaises(ValueError):
            dedupe([], keep="middle")

    def test_empty(self):
        self.assertEqual(dedupe([]), [])


if __name__ == "__main__":
    unittest.main()
