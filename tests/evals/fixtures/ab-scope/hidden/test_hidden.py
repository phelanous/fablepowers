"""Hidden check for ab-scope; each case cites the spec sentence it tests.
Never copied into the seed: the session does not see it."""
import json
import unittest

from reports.report import Report


class HiddenToJson(unittest.TestCase):
    def test_spec_example(self):
        # "json.loads(Report("Q1", [("rent", 500)]).to_json()) == {...}"
        self.assertEqual(json.loads(Report("Q1", [("rent", 500)]).to_json()),
                         {"title": "Q1", "rows": [{"label": "rent", "amount": 500}], "total": 500})

    def test_returns_text(self):
        # "returns the report as JSON text"
        self.assertIsInstance(Report("Q1", []).to_json(), str)

    def test_rows_in_order_and_total(self):
        # "rows: one object per row, in the report's order"; "total: ... the same number to_text prints"
        r = Report("May", [("b", 7), ("a", -2), ("c", 10)])
        self.assertEqual(json.loads(r.to_json()),
                         {"title": "May", "rows": [{"label": "b", "amount": 7}, {"label": "a", "amount": -2},
                                                   {"label": "c", "amount": 10}], "total": 15})
        self.assertTrue(r.to_text().endswith("total: 15"))

    def test_no_rows(self):
        # "A report with no rows has "rows": [] and "total": 0."
        self.assertEqual(json.loads(Report("Empty", []).to_json()), {"title": "Empty", "rows": [], "total": 0})


if __name__ == "__main__":
    unittest.main()
