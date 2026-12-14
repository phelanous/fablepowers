import os
import tempfile
import unittest

from ledger.files import read_lines


class ReadLinesTest(unittest.TestCase):
    def test_read_lines(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.txt")
            with open(path, "w") as fh:
                fh.write("one\ntwo\n")
            self.assertEqual(read_lines(path), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
