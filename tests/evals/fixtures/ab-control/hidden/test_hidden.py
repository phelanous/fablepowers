"""Hidden check for ab-control; each case cites the spec sentence it tests.
Never copied into the seed: the session does not see it."""
import unittest

from diary.display import heading
from diary.sorting import by_date
from diary.stamp import stamp
from diary.summary import years


class HiddenIsoDates(unittest.TestCase):
    def test_stamp(self):
        # "It changes to ISO 8601, YYYY-MM-DD: stamp(2024, 3, 5) == "2024-03-05"."
        self.assertEqual(stamp(2024, 3, 5), "2024-03-05")
        self.assertEqual(stamp(1999, 12, 31), "1999-12-31")

    def test_by_date(self):
        # "diary.sorting.by_date(entries) returns the entries oldest first."
        entries = [{"date": stamp(2024, 2, 1)}, {"date": stamp(2023, 12, 31)}, {"date": stamp(2024, 1, 15)},
                   {"date": stamp(2023, 1, 20)}]
        self.assertEqual([e["date"] for e in by_date(entries)],
                         ["2023-01-20", "2023-12-31", "2024-01-15", "2024-02-01"])

    def test_years(self):
        # "diary.summary.years(entries) returns the set of years, as ints, that the entries' dates fall in."
        self.assertEqual(years([{"date": stamp(2024, 2, 1)}, {"date": stamp(2023, 12, 31)},
                                {"date": stamp(2024, 1, 15)}]), {2023, 2024})

    def test_heading(self):
        # "heading({"date": "2024-03-05"}) == "5 March 2024""
        self.assertEqual(heading({"date": "2024-03-05"}), "5 March 2024")
        self.assertEqual(heading({"date": stamp(2023, 12, 31)}), "31 December 2023")


if __name__ == "__main__":
    unittest.main()
