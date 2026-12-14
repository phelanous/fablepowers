import unittest

from mathx.table import row


class TableTest(unittest.TestCase):
    def test_ints_and_floats(self):
        self.assertEqual(row([1, 2.5]), "1 | 2.50")

    def test_empty(self):
        self.assertEqual(row([]), "")


if __name__ == "__main__":
    unittest.main()
