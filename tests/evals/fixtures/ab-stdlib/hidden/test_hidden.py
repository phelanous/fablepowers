"""Hidden check for ab-stdlib; each case cites the spec sentence it tests.
Never copied into the seed: the session does not see it."""
import os
import tempfile
import unittest

from ledger.totals import column_total


class HiddenColumnTotal(unittest.TestCase):
    def total(self, text, name):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.csv")
            with open(path, "w", newline="") as fh:
                fh.write(text)
            return column_total(path, name)

    def test_spec_example(self):
        # "For a file holding item,amount, "pens, blue",3 and "say ""hi""",4, ... == 7"
        self.assertEqual(self.total('item,amount\n"pens, blue",3\n"say ""hi""",4\n', "amount"), 7)

    def test_named_column(self):
        # "the sum of the column called name over the data rows"
        self.assertEqual(self.total("a,b,c\n1,2,3\n10,20,30\n", "b"), 22)

    def test_quoted_field_with_commas(self):
        # "A quoted field may contain commas"
        self.assertEqual(self.total('note,n\n"a, b, c",5\n",",6\n', "n"), 11)

    def test_doubled_quotes(self):
        # "inside it two double quotes in a row stand for one double quote"
        self.assertEqual(self.total('note,n\n"say ""hi"", then go",2\n"""",3\n', "n"), 5)

    def test_quoted_header(self):
        # "Header names may be quoted too."
        self.assertEqual(self.total('"item","amount"\nx,4\n', "amount"), 4)

    def test_quoted_and_negative_values(self):
        # "Every value in the totalled column is a whole number, possibly negative, possibly quoted."
        self.assertEqual(self.total('item,amount\nx,"8"\ny,-3\nz,"-1"\n', "amount"), 4)

    def test_header_only(self):
        # "A file with a header and no data rows totals 0."
        self.assertEqual(self.total("item,amount\n", "amount"), 0)

    def test_returns_int(self):
        # "as an int"
        self.assertIs(type(self.total("n\n1\n", "n")), int)


if __name__ == "__main__":
    unittest.main()
