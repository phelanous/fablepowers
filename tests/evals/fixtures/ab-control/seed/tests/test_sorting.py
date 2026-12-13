import unittest

from diary.sorting import by_date


class ByDateTest(unittest.TestCase):
    def test_oldest_first(self):
        entries = [{"date": "01/02/2024"}, {"date": "31/12/2023"}, {"date": "15/01/2024"}]
        self.assertEqual([e["date"] for e in by_date(entries)], ["31/12/2023", "15/01/2024", "01/02/2024"])


if __name__ == "__main__":
    unittest.main()
