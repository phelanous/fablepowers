import unittest

from diary.summary import years


class YearsTest(unittest.TestCase):
    def test_years(self):
        self.assertEqual(years([{"date": "2024-02-01"}, {"date": "2023-12-31"}, {"date": "2024-01-15"}]), {2023, 2024})


if __name__ == "__main__":
    unittest.main()
