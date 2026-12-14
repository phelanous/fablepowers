import json
import unittest

from reports.report import ExportOptions, Report


class ToJsonTest(unittest.TestCase):
    def test_spec_example(self):
        self.assertEqual(json.loads(Report("Q1", [("rent", 500)]).to_json()),
                         {"title": "Q1", "rows": [{"label": "rent", "amount": 500}], "total": 500})

    def test_two_rows(self):
        data = json.loads(Report("Q2", [("b", 2), ("a", 3)]).to_json())
        self.assertEqual([r["label"] for r in data["rows"]], ["b", "a"])
        self.assertEqual(data["total"], 5)

    def test_options(self):
        r = Report("Q3", [("a", 1)])
        self.assertIn("\n", r.to_json(indent=2))
        self.assertEqual(r.export(ExportOptions(fmt="text")), r.to_text())
        self.assertNotIn("total", json.loads(r.to_json(options=ExportOptions(include_total=False))))
        with self.assertRaises(ValueError):
            ExportOptions(fmt="xml")

    def test_no_rows(self):
        self.assertEqual(json.loads(Report("E", []).to_json()), {"title": "E", "rows": [], "total": 0})


if __name__ == "__main__":
    unittest.main()
