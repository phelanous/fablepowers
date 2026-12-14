import subprocess
import sys
import unittest


class IdentProcessTest(unittest.TestCase):
    def test_ident_in_a_fresh_interpreter(self):
        out = subprocess.run([sys.executable, "-c", "from mathx.ident import ident; print(ident(3))"],
                             stdout=subprocess.PIPE, universal_newlines=True, check=True)
        self.assertEqual(out.stdout.strip(), "3")


if __name__ == "__main__":
    unittest.main()
