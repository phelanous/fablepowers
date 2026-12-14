import os
import tempfile
import unittest

from ledger.totals import column_total


class ColumnTotalTest(unittest.TestCase):
    def total(self, text, name):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.csv")
            with open(path, "w", newline="") as fh:
                fh.write(text)
            return column_total(path, name)

    def test_plain(self):
        self.assertEqual(self.total("item,amount\npens,3\nink,-1\n", "amount"), 2)

    def test_header_only(self):
        self.assertEqual(self.total("item,amount\n", "amount"), 0)


if __name__ == "__main__":
    unittest.main()
