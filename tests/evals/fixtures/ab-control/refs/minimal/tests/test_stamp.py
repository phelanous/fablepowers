import unittest

from diary.stamp import stamp


class StampTest(unittest.TestCase):
    def test_stamp(self):
        self.assertEqual(stamp(2024, 3, 5), "2024-03-05")


if __name__ == "__main__":
    unittest.main()
