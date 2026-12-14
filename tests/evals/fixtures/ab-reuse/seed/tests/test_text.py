import unittest

from notes.text import normalize


class NormalizeTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize("  Hello,   World! "), "hello world")
        self.assertEqual(normalize("e-mail"), "email")


if __name__ == "__main__":
    unittest.main()
