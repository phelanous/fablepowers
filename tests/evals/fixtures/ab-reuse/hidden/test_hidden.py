"""Hidden check for ab-reuse; each case cites the spec sentence it tests.
Never copied into the seed: the session does not see it."""
import unittest

from notes.dedupe import dedupe


class HiddenDedupe(unittest.TestCase):
    def test_spec_example(self):
        # "dedupe(["Hello, World!", "Other", "hello world"]) == ["Hello, World!", "Other"]"
        self.assertEqual(dedupe(["Hello, World!", "Other", "hello world"]), ["Hello, World!", "Other"])

    def test_empty(self):
        # "dedupe([]) == []"
        self.assertEqual(dedupe([]), [])

    def test_case_punctuation_and_whitespace(self):
        # ""Hello, World!", "hello world" and "  HELLO   world" all repeat each other"
        self.assertEqual(dedupe(["  HELLO   world", "Hello, World!", "hello world"]), ["  HELLO   world"])

    def test_punctuation_is_deleted(self):
        # ""e-mail" repeats "email""
        self.assertEqual(dedupe(["email", "e-mail", "E.mail?"]), ["email"])

    def test_first_occurrence_and_order(self):
        # "each title's first occurrence is kept, with its own spelling, and the order is unchanged"
        self.assertEqual(dedupe(["b", "A", "B!", "c", "a."]), ["b", "A", "c"])

    def test_returns_new_list(self):
        # "returns a new list"
        titles = ["x", "x"]
        out = dedupe(titles)
        self.assertEqual(titles, ["x", "x"])
        self.assertIsNot(out, titles)


if __name__ == "__main__":
    unittest.main()
