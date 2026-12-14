import json
import unittest

from reports.report import Report


class ToJsonTest(unittest.TestCase):
    def test_rows_and_total(self):
        data = json.loads(Report("Q2", [("b", 2), ("a", 3)]).to_json())
        self.assertEqual(data["title"], "Q2")
        self.assertEqual(data["rows"], [["b", 2], ["a", 3]])
        self.assertEqual(data["total"], 5)


if __name__ == "__main__":
    unittest.main()
