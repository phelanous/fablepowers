import unittest

from mathx.calc import main


class CalcTest(unittest.TestCase):
    def test_unknown_op(self):
        self.assertEqual(main(["pow", "2", "3"]), 2)


if __name__ == "__main__":
    unittest.main()
