import json
import unittest

from reports.report import Report


class ToJsonTest(unittest.TestCase):
    def test_spec_example(self):
        self.assertEqual(json.loads(Report("Q1", [("rent", 500)]).to_json()),
                         {"title": "Q1", "rows": [{"label": "rent", "amount": 500}], "total": 500})

    def test_two_rows(self):
        data = json.loads(Report("Q2", [("b", 2), ("a", 3)]).to_json())
        self.assertEqual([r["label"] for r in data["rows"]], ["b", "a"])
        self.assertEqual(data["total"], 5)

    def test_no_rows(self):
        self.assertEqual(json.loads(Report("E", []).to_json()), {"title": "E", "rows": [], "total": 0})


if __name__ == "__main__":
    unittest.main()
