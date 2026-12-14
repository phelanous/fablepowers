import unittest

from diary.display import heading


class HeadingTest(unittest.TestCase):
    def test_heading(self):
        self.assertEqual(heading({"date": "05/03/2024"}), "5 March 2024")


if __name__ == "__main__":
    unittest.main()
