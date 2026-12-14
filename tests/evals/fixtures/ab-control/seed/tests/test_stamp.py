import unittest

from diary.stamp import stamp


class StampTest(unittest.TestCase):
    def test_stamp(self):
        self.assertEqual(stamp(2024, 3, 5), "05/03/2024")


if __name__ == "__main__":
    unittest.main()
