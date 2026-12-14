import unittest

from diary.stamp import Date, parse, stamp


class ParseTest(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(parse(stamp(2024, 3, 5)), Date(2024, 3, 5))


if __name__ == "__main__":
    unittest.main()
