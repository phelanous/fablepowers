import unittest

from reports.report import Report


class ReportTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(Report("Q1", [("rent", 500), ("food", 120)]).total(), 620)

    def test_to_text(self):
        self.assertEqual(Report("Q1", [("rent", 500)]).to_text(), "Q1\nrent: 500\ntotal: 500")


if __name__ == "__main__":
    unittest.main()
