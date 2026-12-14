import unittest

from diary.display import heading


class HeadingTest(unittest.TestCase):
    def test_heading(self):
        self.assertEqual(heading({"date": "2024-03-05"}), "5 March 2024")


if __name__ == "__main__":
    unittest.main()
