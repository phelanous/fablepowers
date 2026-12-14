import unittest

from diary.sorting import by_date


class ByDateTest(unittest.TestCase):
    def test_oldest_first(self):
        entries = [{"date": "2024-02-01"}, {"date": "2023-12-31"}, {"date": "2024-01-15"}]
        self.assertEqual([e["date"] for e in by_date(entries)], ["2023-12-31", "2024-01-15", "2024-02-01"])


if __name__ == "__main__":
    unittest.main()
