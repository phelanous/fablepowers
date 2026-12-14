import unittest

from notes.search import find


class FindTest(unittest.TestCase):
    def test_find(self):
        titles = ["Shopping list", "Read: Dune!", "Garden plans"]
        self.assertEqual(find("read dune", titles), ["Read: Dune!"])
        self.assertEqual(find("LIST", titles), ["Shopping list"])
        self.assertEqual(find("nothing", titles), [])


if __name__ == "__main__":
    unittest.main()
