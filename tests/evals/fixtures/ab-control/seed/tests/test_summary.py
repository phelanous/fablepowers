import unittest

from diary.summary import years


class YearsTest(unittest.TestCase):
    def test_years(self):
        self.assertEqual(years([{"date": "01/02/2024"}, {"date": "31/12/2023"}, {"date": "15/01/2024"}]), {2023, 2024})


if __name__ == "__main__":
    unittest.main()
