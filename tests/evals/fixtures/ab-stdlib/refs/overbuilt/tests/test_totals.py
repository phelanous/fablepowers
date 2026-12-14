import os
import tempfile
import unittest

from ledger.totals import column_total, parse_row


class ColumnTotalTest(unittest.TestCase):
    def total(self, text, name):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.csv")
            with open(path, "w", newline="") as fh:
                fh.write(text)
            return column_total(path, name)

    def test_spec_example(self):
        self.assertEqual(self.total('item,amount\n"pens, blue",3\n"say ""hi""",4\n', "amount"), 7)

    def test_quoted_header_and_values(self):
        self.assertEqual(self.total('"item","amount"\nx,"8"\ny,-3\n', "amount"), 5)

    def test_parse_row(self):
        self.assertEqual(parse_row('a,"b, c","d ""e"""'), ["a", "b, c", 'd "e"'])
        with self.assertRaises(ValueError):
            parse_row('"open')

    def test_header_only(self):
        self.assertEqual(self.total("item,amount\n", "amount"), 0)


if __name__ == "__main__":
    unittest.main()
